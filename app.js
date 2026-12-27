/* Local Transcriber - frontend logic. No frameworks, no build step. */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  $("open-file").onclick = () => { if (!running) $("file-input").click(); };
  $("help").onclick = () => $("manual").showModal();
  const clock = document.querySelector(".tray time");
  function updateClock() { clock.textContent = new Date().toLocaleTimeString("pl-PL", {hour: "2-digit", minute: "2-digit"}); }
  updateClock();
  setInterval(updateClock, 10000);

  const els = {
    dropzone: $("dropzone"),
    fileInput: $("file-input"),
    fileInfo: $("file-info"),
    fileName: $("file-name"),
    fileMeta: $("file-meta"),
    clearFile: $("clear-file"),
    language: $("language"),
    transcribeBtn: $("transcribe-btn"),
    cancelBtn: $("cancel-btn"),
    progressWrap: $("progress-wrap"),
    barFill: $("bar-fill"),
    progressText: $("progress-text"),
    status: $("status"),
    error: $("error"),
    transcriptCard: $("transcript-card"),
    transcript: $("transcript"),
    copyBtn: $("copy-btn"),
    downloadBtn: $("download-btn"),
    modelStatus: $("model-status"),
    modelStatusText: $("model-status-text"),
  };

  let file = null;
  let controller = null;
  let running = false;
  let paragraphs = [];
  let timer = null;
  let startedAt = 0;
  let prog = { done: 0, total: 0, eta: 0 };

  /* ---------------- formatting ---------------- */
  function fmtBytes(n) {
    if (n >= 1e9) return (n / 1e9).toFixed(2).replace(".", ",") + " GB";
    if (n >= 1e6) return (n / 1e6).toFixed(1).replace(".", ",") + " MB";
    return Math.round(n / 1e3) + " KB";
  }

  function fmtDur(sec) {
    if (!isFinite(sec) || sec < 0) return "\u2014";
    const s = Math.round(sec);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const r = s % 60;
    return h > 0
      ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`
      : `${m}:${String(r).padStart(2, "0")}`;
  }

  function fmtEta(sec) {
    if (!isFinite(sec) || sec <= 0) return "szacuję czas…";
    if (sec < 90) return `jeszcze ok. ${Math.ceil(sec)} s`;
    return `jeszcze ok. ${Math.ceil(sec / 60)} min`;
  }

  /* ---------------- flavor text ---------------- */
  const DONE_QUIPS = [
    "Szybciej niż Martin przy zmywaniu! 🏆",
    "Ani bajt nie opuścił tego Maca. Chmura się boczy. ☁️",
    "Whisper zasłużyła na drzemkę. 😴",
    "No i już! ⚡ Nawet czajnik nie zdążył zagwizdać.",
    "Podczas spisywania nie ucierpiał żaden abonament. 💛",
  ];
  let quipIdx = 0;
  function nextQuip() {
    return DONE_QUIPS[quipIdx++ % DONE_QUIPS.length];
  }

  /* ---------------- small UI helpers ---------------- */
  function setStatus(msg) {
    els.status.textContent = msg;
    els.status.hidden = !msg;
    if (msg) els.error.hidden = true;
  }

  function setError(msg) {
    els.error.textContent = msg;
    els.error.hidden = !msg;
    if (msg) els.status.hidden = true;
  }

  function setRunningUI(on) {
    running = on;
    els.transcribeBtn.disabled = on || !file;
    els.transcribeBtn.textContent = on ? "Spisuję…" : "Transkrybuj";
    els.clearFile.disabled = on;
    els.cancelBtn.hidden = !on;
    els.dropzone.classList.toggle("disabled", on);
    els.language.disabled = on;
    if (on) setError("");
  }

  function renderProgress() {
    const pct = prog.total ? Math.round((prog.done / prog.total) * 100) : 0;
    els.barFill.style.width = pct + "%";
    const elapsed = (Date.now() - startedAt) / 1000;
    els.progressText.textContent =
      `Fragmenty: ${prog.done}/${prog.total} · ${pct}% · ` +
      `czas: ${fmtDur(elapsed)}` + (prog.done < prog.total ? ` · ${fmtEta(prog.eta)}` : "");
  }

  /* ---------------- startup banner ---------------- */
  const banner = $("offline-banner");
  const bannerText = $("banner-text");
  function showBanner(msg) {
    bannerText.textContent = msg;
    banner.hidden = false;
  }
  if (location.protocol === "file:") {
    showBanner(
      "Ta strona jest otwarta prosto z folderu. Żeby spisać nagranie, " +
      "kliknij dwukrotnie start.command. Program sam otworzy stronę pod adresem " +
      "127.0.0.1. To tylko Twój Mac rozmawia ze sobą. Nic nie trafia do internetu.");
  }

  /* ---------------- model status ---------------- */
  fetch("status")
    .then((r) => r.json())
    .then((s) => {
      const ok = !!s.ready;
      els.modelStatus.classList.toggle("ok", ok);
      els.modelStatus.classList.toggle("bad", !ok);
      els.modelStatusText.textContent = ok
        ? "Whisper już nie śpi · działa bez internetu 🤫"
        : s.ffmpeg === false
          ? "Brak ffmpeg. W Terminalu wpisz: brew install ffmpeg"
          : "Brak modelu. Najpierw kliknij dwukrotnie setup.command.";
    })
    .catch(() => {
      els.modelStatus.classList.add("bad");
      els.modelStatusText.textContent = "Lokalny serwer nie odpowiada";
    });

  /* ---------------- file picking ---------------- */
  function resetOutput() {
    paragraphs = [];
    els.transcript.innerHTML = "";
    els.transcriptCard.hidden = true;
    els.copyBtn.disabled = true;
    els.copyBtn.textContent = "Kopiuj";
    els.downloadBtn.disabled = true;
    els.progressWrap.hidden = true;
  }

  function setFile(f) {
    file = f;
    resetOutput();
    setStatus("");
    setError("");
    els.fileInfo.hidden = false;
    els.fileName.textContent = f.name;
    els.fileMeta.textContent = fmtBytes(f.size);
    els.transcribeBtn.disabled = false;

    // Duration probe (cosmetic; the server measures the real duration).
    const url = URL.createObjectURL(f);
    const audio = new Audio();
    audio.preload = "metadata";
    audio.onloadedmetadata = () => {
      els.fileMeta.textContent =
        `${fmtBytes(f.size)} \u00b7 ${fmtDur(audio.duration)}`;
      URL.revokeObjectURL(url);
    };
    audio.src = url;
  }

  function clearFile() {
    file = null;
    els.fileInfo.hidden = true;
    els.fileInput.value = "";
    els.transcribeBtn.disabled = true;
  }

  els.dropzone.addEventListener("click", () => {
    if (!running) els.fileInput.click();
  });
  els.dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      if (!running) els.fileInput.click();
    }
  });
  els.fileInput.addEventListener("change", () => {
    if (els.fileInput.files.length) setFile(els.fileInput.files[0]);
  });
  ["dragenter", "dragover"].forEach((ev) =>
    els.dropzone.addEventListener(ev, (e) => {
      e.preventDefault();
      if (!running) els.dropzone.classList.add("drag");
    })
  );
  ["dragleave", "drop"].forEach((ev) =>
    els.dropzone.addEventListener(ev, (e) => {
      e.preventDefault();
      els.dropzone.classList.remove("drag");
    })
  );
  els.dropzone.addEventListener("drop", (e) => {
    if (running) return;
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (f) setFile(f);
  });
  els.clearFile.addEventListener("click", clearFile);

  /* ---------------- streaming transcription ---------------- */
  function stopTimer() {
    if (timer) { clearInterval(timer); timer = null; }
  }

  function handleEvent(ev) {
    switch (ev.type) {
      case "start":
        prog = { done: 0, total: ev.total || 1, eta: 0 };
        startedAt = Date.now();
        els.progressWrap.hidden = false;
        els.barFill.style.width = "0%";
        els.transcriptCard.hidden = false;
        renderProgress();
        stopTimer();
        timer = setInterval(renderProgress, 1000);
        break;

      case "status":
        setStatus(ev.message || "");
        break;

      case "progress":
        prog.done = ev.done;
        prog.total = ev.total;
        prog.eta = ev.eta;
        renderProgress();
        break;

      case "chunk":
        if (ev.text && ev.text.trim()) {
          const nearBottom =
            els.transcript.scrollHeight - els.transcript.scrollTop -
            els.transcript.clientHeight < 120;
          const p = document.createElement("p");
          p.textContent = ev.text.trim();
          els.transcript.appendChild(p);
          paragraphs.push(ev.text.trim());
          els.copyBtn.disabled = false;
          els.downloadBtn.disabled = false;
          if (nearBottom) els.transcript.scrollTop = els.transcript.scrollHeight;
        }
        break;

      case "done":
        stopTimer();
        prog.done = prog.total;
        renderProgress();
        setStatus(
          `Gotowe! Długość nagrania: ${fmtDur(ev.duration)}, czas spisywania: ${fmtDur(ev.elapsed)}. ` +
          nextQuip());
        break;

      case "cancelled":
        stopTimer();
        setStatus("Anulowano. Whisper wraca pod kołdrę. 😴");
        break;

      case "error":
        stopTimer();
        setError(ev.message || "Nieznany błąd serwera");
        break;
    }
  }

  async function start() {
    if (!file || running) return;
    setRunningUI(true);
    resetOutput();
    setStatus("Wysyłam nagranie na 127.0.0.1. To serwer godny zaufania: mieszka w Twoim Macu.");
    controller = new AbortController();

    try {
      const res = await fetch("transcribe", {
        method: "POST",
        headers: {
          "X-Language": els.language.value,
          "X-Filename": encodeURIComponent(file.name),
        },
        body: file,
        signal: controller.signal,
      });

      if (!res.ok || !res.body) {
        let msg = `Błąd serwera (${res.status})`;
        try { msg = (await res.json()).error || msg; } catch { /* keep default */ }
        throw new Error(msg);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let nl;
        while ((nl = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, nl).trim();
          buf = buf.slice(nl + 1);
          if (!line) continue;
          try {
            handleEvent(JSON.parse(line));
          } catch (e) {
            console.warn("Pominięto nieprawidłowy wpis w strumieniu zdarzeń", line, e);
          }
        }
      }
    } catch (err) {
      if (err.name === "AbortError") {
        setStatus("Anulowano. Whisper wraca pod kołdrę. 😴");
      } else if (err instanceof TypeError) {
        // Network-level failure: the local server is gone (auto-stopped).
        setError("Program chyba przysnął. 💤 Kliknij jego ikonę w Docku, żeby go obudzić, i spróbuj ponownie.");
      } else {
        setError(`Coś poszło nie tak: ${err.message}`);
      }
      try { await fetch("cancel", { method: "POST" }); } catch { /* ignore */ }
    } finally {
      stopTimer();
      setRunningUI(false);
    }
  }

  els.transcribeBtn.addEventListener("click", start);

  els.cancelBtn.addEventListener("click", () => {
    if (controller) controller.abort();
    fetch("cancel", { method: "POST" }).catch(() => {});
  });

  /* ---------------- copy / download ---------------- */
  function fullText() {
    return paragraphs.join("\n\n");
  }

  els.copyBtn.addEventListener("click", async () => {
    const text = fullText();
    if (!text) return;
    let copied = false;
    try {
      await navigator.clipboard.writeText(text);
      copied = true;
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      try { copied = document.execCommand("copy"); } catch { /* ignore */ }
      ta.remove();
    }
    if (copied) {
      els.copyBtn.textContent = "Skopiowano!";
      setTimeout(() => { els.copyBtn.textContent = "Kopiuj"; }, 1600);
    }
  });

  els.downloadBtn.addEventListener("click", () => {
    const text = fullText();
    if (!text || !file) return;
    const base = file.name.replace(/\.[^.]+$/, "") || "transkrypcja";
    const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = base + ".txt";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  });

  /* ---------------- easter eggs 🥚 ---------------- */
  const toast = $("egg-toast");
  const title = $("app-title");
  let toastTimer = null;

  function showToast(msg) {
    toast.textContent = msg;
    toast.hidden = false;
    toast.classList.remove("pop");
    void toast.offsetWidth;          // restart the animation
    toast.classList.add("pop");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toast.hidden = true; }, 4200);
  }

  function confetti() {
    const colors = ["#f43f5e", "#f59e0b", "#10b981", "#3b82f6",
                    "#8b5cf6", "#eab308", "#ec4899"];
    for (let i = 0; i < 90; i++) {
      const piece = document.createElement("div");
      piece.className = "confetti";
      const size = 6 + Math.random() * 6;
      piece.style.left = Math.random() * 100 + "vw";
      piece.style.width = size + "px";
      piece.style.height = size * 0.6 + "px";
      piece.style.background = colors[i % colors.length];
      piece.style.animationDelay = Math.random() * 0.6 + "s";
      piece.style.animationDuration = 1.8 + Math.random() * 1.4 + "s";
      document.body.appendChild(piece);
      setTimeout(() => piece.remove(), 3800);
    }
  }

  function martinIsTheBestSon() {
    showToast("🏆 MARTIN TO NAJLEPSZY SYN 🏆 Potwierdza to ta całkowicie bezstronna strona.");
    confetti();
  }

  // 1) Type "martin" anywhere (and "wow", for the minimalists).
  const KONAMI = ["arrowup", "arrowup", "arrowdown", "arrowdown",
                  "arrowleft", "arrowright", "arrowleft", "arrowright",
                  "b", "a"];
  let typed = "";
  let seq = "";
  window.addEventListener("keydown", (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key.toLowerCase();
    seq = (seq + k).slice(-90);
    if (k.length === 1) typed = (typed + k).slice(-10);
    if (typed.endsWith("martin")) {
      typed = "";
      martinIsTheBestSon();
    } else if (typed.endsWith("wow")) {
      typed = "";
      showToast("😍 Wow! Oto najmniejsza niespodzianka na tej stronie.");
    } else if (seq.endsWith(KONAMI.join(""))) {
      showToast("🎮 Kod Konami! W nagrodę przypominamy: Martin to nadal najlepszy syn.");
      confetti();
    }
  });

  // 2) Click the title five times.
  let titleClicks = 0;
  let titleTimer = null;
  title.addEventListener("click", () => {
    title.classList.remove("wiggle");
    void title.offsetWidth;
    title.classList.add("wiggle");
    titleClicks++;
    clearTimeout(titleTimer);
    titleTimer = setTimeout(() => { titleClicks = 0; }, 1800);
    if (titleClicks >= 5) {
      titleClicks = 0;
      martinIsTheBestSon();
    }
  });

  // 3) For the curious who open the console.
  console.log("%c🏆 MARTIN TO NAJLEPSZY SYN 🏆",
              "font-size:18px; font-weight:bold;");
  console.log("%c(Psst… wpisz „martin” w dowolnym miejscu, " +
              "kliknij tytuł pięć razy albo wypróbuj kod Konami 😉)",
              "color:#888; font-style:italic;");
})();
