/* Microphone capture and the pending-recording API (classic script). */
window.LocalRecorder = (() => {
  "use strict";
  const mimeType = "audio/webm;codecs=opus";
  const catalog = "irena:recordings:catalog";
  const key = id => `irena:recording:${id}`;
  const path = id => `/recordings/${encodeURIComponent(id)}`;
  const localizedError = (pl, en) => Object.assign(new Error(window.uiLanguage.text(pl, en)), { messages: [pl, en] });

  async function request(url, options) {
    const r = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(60000), ...options });
    if (!r.ok) {
      const body = await r.json().catch(() => ({}));
      const error = body.error ? new Error(body.error) : localizedError(`Błąd serwera (${r.status})`, `Server error (${r.status})`);
      throw Object.assign(error, { status: r.status });
    }
    return r;
  }

  async function finish(id) {
    const { name } = await (await request(`${path(id)}/finish`, { method: "POST", signal: undefined })).json();
    if (!name) throw localizedError("Serwer nie podał nazwy MP3.", "The server did not return an MP3 filename.");
    return { id, name };
  }

  // Publish the id and acquire its lifetime lock atomically with respect to list().
  async function create() {
    return navigator.locks.request(catalog, async () => {
      const { id } = await (await request("/recordings", { method: "POST" })).json();
      if (!id) throw localizedError("Serwer nie podał identyfikatora nagrania.", "The server did not return a recording ID.");
      return new Promise((resolve, reject) => {
        navigator.locks.request(key(id), () => new Promise(release => resolve({ id, release }))).catch(reject);
      });
    });
  }

  async function list() {
    return navigator.locks.request(catalog, { mode: "shared" }, async () => {
      const { pending } = await (await request("/recordings")).json();
      const { held } = await navigator.locks.query();
      const active = new Set(held.map(lock => lock.name));
      return pending.filter(item => !active.has(key(item.id)));
    });
  }

  async function recover(id) {
    return navigator.locks.request(key(id), { ifAvailable: true }, lock => {
      if (!lock) throw localizedError("Inna karta nadal używa tego nagrania.", "Another tab is still using this recording.");
      return finish(id);
    });
  }

  async function upload(id, seq, blob) {
    for (let attempt = 0; ; attempt++) {
      try {
        await request(`${path(id)}/chunk?seq=${seq}`, {
          method: "POST", headers: { "Content-Type": mimeType }, body: blob,
        });
        return;
      } catch (err) {
        if (attempt === 2 || (err.status < 500 && err.status !== 429)) throw err;
        await new Promise(resolve => setTimeout(resolve, 400 * (attempt + 1)));
      }
    }
  }

  async function capture({ live, levels, stopping }) {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    let session, ctx, tick;
    function cleanup() {
      clearInterval(tick);
      stream.getTracks().forEach(track => track.stop());
      if (ctx && ctx.state !== "closed") ctx.close().catch(() => {});
      ctx = null;
    }
    try {
      const rec = new MediaRecorder(stream, { mimeType });
      ctx = new AudioContext();
      const analyser = ctx.createAnalyser();
      ctx.createMediaStreamSource(stream).connect(analyser);
      const samples = new Float32Array(analyser.fftSize);
      session = await create();
      let seq = 0, backlog = 0, failure, warning = "";
      let uploads = Promise.resolve();
      function stop() {
        if (rec.state !== "inactive") { rec.stop(); stopping(); }
      }
      const stopped = new Promise(resolve => { rec.onstop = resolve; });
      rec.onerror = event => { failure = event.error || localizedError("Błąd mikrofonu.", "Microphone error."); stop(); };
      rec.ondataavailable = ({ data }) => {
        if (!data.size || failure) return;
        const n = seq++;
        backlog++;
        uploads = uploads.then(async () => {
          if (!failure) await upload(session.id, n, data);
        }).catch(err => { failure = err; stop(); }).finally(() => { backlog--; });
        // Stop early rather than buffering an unbounded offline recording.
        if (backlog >= 3 && rec.state !== "inactive") {
          warning = ["Zatrzymano nagrywanie: zapis nie nadążał za mikrofonem.", "Recording stopped: audio could not be saved fast enough."];
          stop();
        }
      };
      stream.getAudioTracks()[0].onended = stop;
      rec.start(3000);
      const start = performance.now();
      live(stop);
      tick = setInterval(() => {
        analyser.getFloatTimeDomainData(samples);
        let sum = 0;
        for (const sample of samples) sum += sample * sample;
        levels((performance.now() - start) / 1000, Math.sqrt(sum / samples.length));
      }, 150);
      await stopped; // Last dataavailable precedes stop, even for a short take.
      cleanup();
      stopping();
      await uploads;
      if (failure) throw failure;
      return { ...await finish(session.id), warning };
    } finally {
      cleanup();
      session?.release();
    }
  }
  return { capture, list, recover, path, supported: () => !!(navigator.locks &&
    navigator.mediaDevices?.getUserMedia && window.MediaRecorder?.isTypeSupported(mimeType)) };
})();
