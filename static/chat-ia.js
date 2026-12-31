/* Chat flotante conectado a Qwen (Raspberry Pi 4B) vía /api/ia */
'use strict';

(function () {
  let ultimaLectura = null;

  document.addEventListener('lectura', e => {
    if (e && e.detail) ultimaLectura = e.detail;
  });

  const fab = document.createElement('button');
  fab.type = 'button';
  fab.className = 'ia-fab';
  fab.setAttribute('aria-label', 'Abrir chat con la IA de la quebrada');
  fab.innerHTML = '<span class="ia-fab-dot" aria-hidden="true"></span><span>Pregúntale a la quebrada</span>';

  const panel = document.createElement('aside');
  panel.className = 'ia-panel';
  panel.hidden = true;
  panel.setAttribute('aria-label', 'Chat con Qwen de Miraflores');
  panel.innerHTML = `
    <div class="ia-head">
      <div class="ia-head-info">
        <strong>Asistente de Miraflores</strong>
        <small>Qwen local · Raspberry Pi 4B</small>
      </div>
      <button type="button" class="ia-close" aria-label="Cerrar chat">&times;</button>
    </div>
    <div class="ia-mensajes" id="ia-mensajes" aria-live="polite">
      <div class="ia-msg bot">Hola, soy el asistente local de la quebrada Miraflores (Qwen). Pregúntame sobre el estado actual del agua, alertas o cualquier variable.</div>
    </div>
    <div class="ia-chips" id="ia-chips">
      <button type="button">¿Cómo está la quebrada ahora?</button>
      <button type="button">¿Hay alguna alerta?</button>
      <button type="button">¿El agua está bien para peces?</button>
    </div>
    <form class="ia-form" id="ia-form">
      <input id="ia-input" type="text" placeholder="Escribe tu pregunta..." autocomplete="off" required>
      <button id="ia-enviar" type="submit">Enviar</button>
    </form>
  `;

  document.body.appendChild(fab);
  document.body.appendChild(panel);

  const mensajes = panel.querySelector('#ia-mensajes');
  const form = panel.querySelector('#ia-form');
  const input = panel.querySelector('#ia-input');
  const btnEnviar = panel.querySelector('#ia-enviar');
  const chips = panel.querySelector('#ia-chips');

  const abrirCerrar = () => {
    panel.hidden = !panel.hidden;
    if (!panel.hidden) input.focus();
  };
  fab.addEventListener('click', abrirCerrar);
  panel.querySelector('.ia-close').addEventListener('click', () => { panel.hidden = true; });

  function agregarMsg(clase, texto) {
    const div = document.createElement('div');
    div.className = 'ia-msg ' + clase;
    div.textContent = texto;
    mensajes.appendChild(div);
    mensajes.scrollTop = mensajes.scrollHeight;
    return div;
  }

  async function enviarPregunta(texto) {
    const pregunta = texto.trim();
    if (!pregunta || btnEnviar.disabled) return;
    input.value = '';
    btnEnviar.disabled = true;
    agregarMsg('user', pregunta);
    const bot = agregarMsg('bot', 'Consultando a Qwen en la Raspberry Pi…');

    try {
      const resp = await fetch('/api/ia', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pregunta, lectura: ultimaLectura })
      });
      if (!resp.ok) {
        let detalle = 'No se pudo conectar con la Raspberry Pi.';
        try {
          const j = await resp.json();
          if (j.error) detalle = j.error;
        } catch (_) {}
        bot.className = 'ia-msg err';
        bot.textContent = detalle;
        return;
      }
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      bot.textContent = '';
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        bot.textContent += dec.decode(value, { stream: true });
        mensajes.scrollTop = mensajes.scrollHeight;
      }
      if (!bot.textContent.trim()) {
        bot.textContent = 'Qwen no devolvió texto. Intenta de nuevo.';
      }
    } catch (_) {
      bot.className = 'ia-msg err';
      bot.textContent = 'Error de red al hablar con /api/ia.';
    } finally {
      btnEnviar.disabled = false;
      input.focus();
    }
  }

  form.addEventListener('submit', e => {
    e.preventDefault();
    enviarPregunta(input.value);
  });

  chips.addEventListener('click', e => {
    if (e.target.tagName === 'BUTTON') enviarPregunta(e.target.textContent);
  });
})();
