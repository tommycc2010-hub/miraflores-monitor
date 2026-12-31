"""Servidor del monitor de quebradas Guardianes de Miraflores.

GET  /datos  devuelve la ultima lectura recibida.
POST /datos  acepta una lectura del sensor. Requiere la cabecera
             ``Authorization: Bearer <API_TOKEN>``; el token se configura
             con la variable de entorno API_TOKEN (en Render: Environment).
"""

import hmac
import json
import logging
import os
import re
import urllib.error
import urllib.request
from typing import Any

from flask import Flask, Response, jsonify, request, send_file, stream_with_context
from flask_cors import CORS

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("miraflores")

app = Flask(__name__)
CORS(app)

API_TOKEN = os.environ.get("API_TOKEN", "")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://192.168.78.235:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:1.5b")
TUNNEL_URL_RE = re.compile(r"^https://[a-z0-9-]+\.trycloudflare\.com$")
PI_URL_FILE = "/tmp/miraflores_ollama_url.txt"


def obtener_ollama_url() -> str:
    try:
        with open(PI_URL_FILE, encoding="utf-8") as f:
            u = f.read().strip().rstrip("/")
            if u:
                return u
    except OSError:
        pass
    return OLLAMA_URL

NIVELES_VALIDOS = frozenset({"ALTO", "BAJO"})

# Rangos fisicamente posibles (min, max) para cada lectura numerica.
RANGOS_NUMERICOS: dict[str, tuple[float, float]] = {
    "tds": (0, 10000),
    "turbidez": (0, 5000),
    "ph": (0, 14),
    "temperatura": (-10, 60),
    "humedad": (0, 100),
    "conductividad": (0, 20000),
    "oxigeno": (0, 20),
}

CAMPOS_PERMITIDOS = frozenset(RANGOS_NUMERICOS) | {"nivel"}

datos: dict[str, Any] = {
    "tds": 0,
    "turbidez": 0,
    "ph": 7.0,
    "nivel": "BAJO",
}


def error(mensaje: str, status: int) -> tuple[Response, int]:
    return jsonify({"status": "error", "error": mensaje}), status


def token_valido(cabecera: str) -> bool:
    prefijo = "Bearer "
    if not cabecera.startswith(prefijo):
        return False
    return hmac.compare_digest(cabecera[len(prefijo):], API_TOKEN)


def validar_lectura(payload: Any) -> str | None:
    """Devuelve un mensaje de error, o None si la lectura es valida."""
    if not isinstance(payload, dict) or not payload:
        return "Se esperaba un objeto JSON con al menos un campo"

    desconocidos = set(payload) - CAMPOS_PERMITIDOS
    if desconocidos:
        return f"Campos no permitidos: {', '.join(sorted(desconocidos))}"

    for campo, valor in payload.items():
        if campo == "nivel":
            if valor not in NIVELES_VALIDOS:
                return "nivel debe ser ALTO o BAJO"
            continue
        if isinstance(valor, bool) or not isinstance(valor, (int, float)):
            return f"{campo} debe ser numerico"
        minimo, maximo = RANGOS_NUMERICOS[campo]
        if not minimo <= valor <= maximo:
            return f"{campo} fuera de rango ({minimo} a {maximo})"
    return None


@app.route("/")
def inicio() -> Response:
    return send_file("index.html")


@app.route("/datos", methods=["POST"])
def recibir_datos() -> tuple[Response, int]:
    global datos
    if not API_TOKEN:
        logger.error("POST /datos rechazado: API_TOKEN no esta configurado")
        return error("Servidor sin token configurado", 503)
    if not token_valido(request.headers.get("Authorization", "")):
        return error("No autorizado", 401)

    payload = request.get_json(silent=True)
    problema = validar_lectura(payload)
    if problema:
        return error(problema, 400)

    datos = {**datos, **payload}
    logger.info("Datos recibidos: %s", datos)
    return jsonify({"status": "ok"}), 200


@app.route("/datos", methods=["GET"])
def enviar_datos() -> Response:
    return jsonify(datos)


@app.route("/api/registrar-pi", methods=["POST"])
def registrar_pi() -> tuple[Response, int]:
    """Permite a la Raspberry Pi registrar automaticamente su URL actual de Cloudflare Tunnel."""
    global OLLAMA_URL
    if not API_TOKEN:
        return error("Servidor sin token configurado", 503)
    if not token_valido(request.headers.get("Authorization", "")):
        return error("No autorizado", 401)
    payload = request.get_json(silent=True) or {}
    nueva_url = str(payload.get("url", "")).strip().rstrip("/")
    if not TUNNEL_URL_RE.match(nueva_url):
        return error("URL de tunel invalida", 400)
    OLLAMA_URL = nueva_url
    try:
        with open(PI_URL_FILE, "w", encoding="utf-8") as f:
            f.write(nueva_url)
    except OSError:
        pass
    logger.info("URL de Raspberry Pi actualizada automaticamente: %s", OLLAMA_URL)
    return jsonify({"status": "ok", "ollama_url": OLLAMA_URL}), 200


@app.route("/api/ia", methods=["POST"])
def consultar_ia() -> Response | tuple[Response, int]:
    """Consulta directamente a Qwen en Ollama (Raspberry Pi 4B) con la lectura viva."""
    payload = request.get_json(silent=True) or {}
    pregunta = str(payload.get("pregunta", "")).strip()
    if not pregunta:
        return error("La pregunta no puede estar vacia", 400)

    lectura = payload.get("lectura") or datos
    sistema = (
        "Eres el asistente de la quebrada Miraflores (La Estrella, Antioquia). "
        "Responde en español, claro y breve (máximo 4 líneas), usando SOLO estos datos actuales. "
        "Rangos sanos: pH 6.5-8.5, turbidez <50 NTU, oxígeno >=7 mg/L, TDS <600 ppm, temp 10-25°C.\n"
        f"Datos: {json.dumps(lectura, ensure_ascii=False)}"
    )
    cuerpo = json.dumps({
        "model": OLLAMA_MODEL,
        "stream": True,
        "keep_alive": "30m",
        "options": {"num_ctx": 1024, "num_predict": 220},
        "messages": [
            {"role": "system", "content": sistema},
            {"role": "user", "content": pregunta},
        ],
    }).encode("utf-8")
    destino = obtener_ollama_url()
    req = urllib.request.Request(
        f"{destino}/api/chat",
        data=cuerpo,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        upstream = urllib.request.urlopen(req, timeout=120)
    except urllib.error.URLError as exc:
        logger.warning("No se pudo conectar con Ollama en la Pi (%s): %s", destino, exc)
        return error(f"No se pudo conectar con Qwen en la Raspberry Pi ({destino})", 502)

    def generar():
        try:
            for line in upstream:
                if not line.strip():
                    continue
                try:
                    chunk = json.loads(line.decode("utf-8"))
                    txt = chunk.get("message", {}).get("content", "")
                    if txt:
                        yield txt
                except json.JSONDecodeError:
                    continue
        finally:
            upstream.close()

    return Response(stream_with_context(generar()), content_type="text/plain; charset=utf-8")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
