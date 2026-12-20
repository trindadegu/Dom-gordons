(function () {
  "use strict";

  // Mantém a posição ao ver horários: sem subir a página nem animar rolagem.
  var key = "dom-gordons-scroll:" + window.location.pathname;
  var saved = window.sessionStorage.getItem(key);
  if (saved !== null) {
    window.sessionStorage.removeItem(key);
    window.scrollTo(0, parseInt(saved, 10) || 0);
  }
  document.querySelectorAll("form[data-preserve-scroll]").forEach(function (form) {
    form.addEventListener("submit", function () {
      window.sessionStorage.setItem(key, String(window.scrollY));
    });
  });

  var toggle = document.querySelector(".chat-toggle");
  var panel = document.querySelector(".chat-panel");
  var close = document.querySelector(".chat-close");
  var form = document.querySelector(".chat-form");
  var input = document.querySelector("#chat-input");
  var messages = document.querySelector(".chat-messages");
  if (!toggle || !panel || !form || !input || !messages) return;

  function setOpen(open) {
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    if (open) input.focus({ preventScroll: true });
  }
  toggle.addEventListener("click", function () { setOpen(panel.hidden); });
  if (close) close.addEventListener("click", function () { setOpen(false); });

  function addMessage(text, who) {
    var item = document.createElement("p");
    item.className = "chat-msg chat-msg-" + who;
    item.textContent = text;
    messages.appendChild(item);
    messages.scrollTop = messages.scrollHeight;
    return item;
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    var text = input.value.trim();
    if (!text) return;
    addMessage(text, "user");
    input.value = "";
    input.disabled = true;
    var pending = addMessage("Digitando…", "agent");
    var data = new FormData(form);
    data.set("message", text);
    fetch(form.dataset.chatUrl, {
      method: "POST",
      body: data,
      headers: { "X-Requested-With": "XMLHttpRequest" },
      credentials: "same-origin"
    }).then(function (response) { return response.json(); })
      .then(function (payload) {
        pending.textContent = payload.reply || payload.error || "Não consegui responder agora.";
      })
      .catch(function () {
        pending.textContent = "Não consegui responder agora. Tente de novo em instantes.";
      })
      .finally(function () {
        input.disabled = false;
        input.focus({ preventScroll: true });
        messages.scrollTop = messages.scrollHeight;
      });
  });
})();
