(() => {
  if (document.getElementById("local-live-subtitles")) return;
  const host = document.createElement("div");
  host.id = "local-live-subtitles";
  const shadow = host.attachShadow({mode: "closed"});
  const style = document.createElement("style");
  style.textContent = `
    :host { position:absolute; inset:0; z-index:2147483647; pointer-events:none; }
    .box { position:absolute; left:5%; right:5%; text-align:center; }
    .line { display:table; margin:3px auto; padding:5px 12px; max-width:100%;
      box-sizing:border-box; color:white; border-radius:6px; line-height:1.4;
      white-space:pre-wrap; overflow-wrap:anywhere; text-shadow:0 1px 2px black;
      font-family:system-ui,sans-serif; }
    .translation { font-weight:600; }
    .status { font:13px/1.5 system-ui,sans-serif; max-width:90%; }
    .error { color:#ffd3d8; pointer-events:auto; }
    button { margin-left:8px; padding:3px 10px; cursor:pointer; }
    [hidden] { display:none !important; }
  `;
  const box = document.createElement("div");
  box.className = "box";
  const original = document.createElement("div");
  original.className = "line original";
  const translation = document.createElement("div");
  translation.className = "line translation";
  const status = document.createElement("div");
  status.className = "line status";
  const statusText = document.createElement("span");
  const retry = document.createElement("button");
  retry.textContent = "重試";
  retry.hidden = true;
  status.append(statusText, retry);
  box.append(original, translation, status);
  shadow.append(style, box);
  let currentState = null;
  let attachedVideo = null;

  async function send(type) {
    try {
      const response = await chrome.runtime.sendMessage({target: "background", type});
      if (!response?.ok) throw new Error(response?.error || "字幕插件無回應。");
    } catch (error) {
      console.error("Subtitle overlay communication failed", error);
      status.hidden = false;
      statusText.textContent = error.message;
    }
  }
  retry.addEventListener("click", () => send("retry"));

  function render(state) {
    currentState = state;
    const {settings, current, phase} = state;
    host.hidden = phase === "idle" || (phase === "stopped" && state.overlayCleared);
    box.style.top = settings.position === "top" ? "8%" : settings.position === "middle" ? "40%" : "";
    box.style.bottom = settings.position === "bottom" ? "12%" : "";
    for (const line of [original, translation, status]) {
      line.style.backgroundColor = `rgba(0,0,0,${settings.opacity})`;
    }
    original.style.fontSize = `${settings.fontSize}px`;
    translation.style.fontSize = `${settings.fontSize}px`;
    original.textContent = current?.original || "";
    translation.textContent = current?.translation
      || (current?.original ? "..." : "");
    original.hidden = !settings.showOriginal || !current?.original;
    translation.hidden = !settings.showTranslation || !current?.original;
    status.hidden = phase === "capturing" && Boolean(current);
    statusText.textContent = state.message;
    retry.hidden = phase !== "error";
    status.classList.toggle("error", phase === "error");
  }

  function ended() {
    if (currentState?.phase === "capturing") send("ended");
  }
  function mount() {
    const player = document.getElementById("movie_player");
    if (player && host.parentNode !== player) player.append(host);
    const video = player?.querySelector("video");
    if (video !== attachedVideo) {
      if (attachedVideo) attachedVideo.removeEventListener("ended", ended);
      attachedVideo = video;
      if (attachedVideo) attachedVideo.addEventListener("ended", ended);
    }
  }
  const observer = new MutationObserver(mount);
  observer.observe(document.documentElement, {childList: true, subtree: true});
  document.addEventListener("yt-navigate-finish", () => { mount(); send("sync"); });
  document.addEventListener("fullscreenchange", mount);
  chrome.runtime.onMessage.addListener((message, sender, respond) => {
    if (sender.id !== chrome.runtime.id || message.target !== "overlay") return false;
    if (message.type === "ping") { mount(); respond({ok: true}); }
    if (message.type === "state") { mount(); render(message.state); respond({ok: true}); }
    return false;
  });
  host.hidden = true;
  mount();
  send("sync");
})();
