(() => {
  "use strict";

  const canvas = document.getElementById("glyph-mound-canvas");
  const form = document.getElementById("hero-agent-form");
  const input = document.getElementById("hero-agent-prompt");
  const micBtn = document.getElementById("gm-mic-btn");
  const statusEl = document.getElementById("gm-status-text");
  const timerEl = document.getElementById("gm-timer");
  const dotEl = document.getElementById("gm-status-dot");

  if (!canvas || !form || !input) return;

  const prefersReduced =
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const ctx = canvas.getContext("2d");

  // Character density ramp from light dust to heavy packed core grains
  const DUST_CHARS = ".,'`·:;~-+";
  const MID_CHARS = "iIl1|/\\()[]{}*x+=?";
  const CORE_CHARS = "#@%&$WMNBQ80";

  let width = 640;
  let height = 94;
  let dpr = Math.min(window.devicePixelRatio || 1, 2);
  let cols = 64;
  const cellW = 9;
  const cellH = 10;

  // Height map for the settled glyph mound (number of grains per column)
  let mound = [];
  let targetBase = [];
  let falling = [];

  let listening = false;
  let recognition = null;
  let audioCtx = null;
  let analyser = null;
  let micStream = null;
  let freqData = null;
  let timerInterval = null;
  let elapsedSec = 0;
  let energy = 0;
  let lastTypeBurst = 0;
  let frame = 0;

  function resize() {
    const rect = canvas.getBoundingClientRect();
    width = Math.max(260, Math.floor(rect.width || 640));
    height = Math.max(76, Math.floor(rect.height || 94));
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const newCols = Math.max(28, Math.floor(width / cellW));
    cols = newCols;
    mound = new Float32Array(cols);
    targetBase = new Float32Array(cols);
    for (let i = 0; i < cols; i++) {
      const nx = (i / (cols - 1)) * 2 - 1;
      const bell = Math.exp(-nx * nx * 4.2);
      targetBase[i] = 0.6 + bell * 1.4;
      mound[i] = targetBase[i];
    }
  }

  function pickChar(ratio) {
    const pool = ratio > 0.62 ? CORE_CHARS : ratio > 0.28 ? MID_CHARS : DUST_CHARS;
    return pool[Math.floor(Math.random() * pool.length)];
  }

  function spawnGrains(count, boost = 1) {
    const maxParticles = prefersReduced ? 18 : 160;
    for (let i = 0; i < count; i++) {
      if (falling.length >= maxParticles) break;
      // Bias drops toward center to form a sculpted bell-curve mound
      const u = (Math.random() + Math.random() + Math.random()) / 3;
      const col = Math.min(cols - 1, Math.max(0, Math.floor(u * cols)));
      falling.push({
        col,
        x: col * cellW + (Math.random() - 0.5) * 4,
        y: Math.random() * 14,
        vy: 0.7 + Math.random() * 1.4 * boost,
        ch: pickChar(Math.random() * 0.8 + 0.2),
        life: 1,
        accent: Math.random() < (listening ? 0.58 : 0.34),
      });
    }
  }

  function relaxMound() {
    // Simple sandpile avalanche rule so peaks slide cleanly into neighboring slopes
    const maxSlope = 1.05;
    for (let i = 1; i < cols - 1; i++) {
      const diffL = mound[i] - mound[i - 1];
      if (diffL > maxSlope) {
        const shift = (diffL - maxSlope) * 0.32;
        mound[i] -= shift;
        mound[i - 1] += shift;
      }
      const diffR = mound[i] - mound[i + 1];
      if (diffR > maxSlope) {
        const shift = (diffR - maxSlope) * 0.32;
        mound[i] -= shift;
        mound[i + 1] += shift;
      }
    }
  }

  function readMicLevel() {
    if (!analyser || !freqData) return 0;
    analyser.getByteFrequencyData(freqData);
    let sum = 0;
    const sampleCount = Math.min(freqData.length, 48);
    for (let i = 0; i < sampleCount; i++) sum += freqData[i];
    return Math.min(1, (sum / (sampleCount * 140)));
  }

  function tick() {
    frame++;
    ctx.clearRect(0, 0, width, height);

    const maxRows = Math.max(5, Math.floor((height - 8) / cellH));
    let targetEnergy = 0;

    if (listening) {
      const liveLevel = readMicLevel();
      // Gentle synthetic fallback pulse when SpeechRecognition runs without Web Audio stream
      const fallback = 0.24 + 0.22 * Math.abs(Math.sin(frame * 0.11)) + 0.14 * Math.abs(Math.cos(frame * 0.23));
      targetEnergy = Math.max(liveLevel, analyser ? liveLevel * 1.15 : fallback);
      if (!prefersReduced && Math.random() < 0.45 + targetEnergy * 0.55) {
        spawnGrains(Math.max(1, Math.round(targetEnergy * 5)), 1 + targetEnergy);
      }
    } else if (Date.now() - lastTypeBurst < 900) {
      targetEnergy = 0.42;
    } else {
      targetEnergy = 0.08 + 0.04 * Math.sin(frame * 0.035);
    }

    energy += (targetEnergy - energy) * 0.14;

    // Gentle gravity decay back toward calm base when idle
    const decayRate = listening ? 0.015 : 0.035;
    for (let i = 0; i < cols; i++) {
      const nx = (i / (cols - 1)) * 2 - 1;
      const bell = Math.exp(-nx * nx * (listening ? 3.2 : 4.2));
      const wave = Math.sin(frame * (listening ? 0.09 : 0.025) + i * 0.34) * (listening ? 1.45 * energy : 0.25);
      const floor = Math.max(0.4, targetBase[i] + bell * energy * (maxRows * 0.62) + wave);
      mound[i] += (floor - mound[i]) * (mound[i] < floor ? 0.16 : decayRate);
      if (mound[i] > maxRows) mound[i] = maxRows;
    }

    relaxMound();

    // Draw settled glyph mound
    ctx.font = '500 10px "JetBrains Mono", ui-monospace, monospace';
    ctx.textBaseline = "bottom";
    ctx.textAlign = "center";

    for (let c = 0; c < cols; c++) {
      const h = Math.floor(mound[c]);
      const x = c * cellW + cellW * 0.5;
      for (let r = 0; r < h; r++) {
        const y = height - 2 - r * cellH;
        const depth = h > 1 ? 1 - r / h : 0.2;
        const isTip = r === h - 1;
        const ch = pickStableChar(c, r, depth, frame);

        if (isTip && (listening || energy > 0.25)) {
          ctx.fillStyle = listening ? "rgba(110, 231, 183, 0.96)" : "rgba(62, 207, 142, 0.72)";
        } else if (depth > 0.55) {
          ctx.fillStyle = listening
            ? `rgba(62, 207, 142, ${0.42 + depth * 0.4})`
            : `rgba(180, 210, 198, ${0.28 + depth * 0.36})`;
        } else {
          ctx.fillStyle = `rgba(120, 140, 132, ${0.24 + depth * 0.3})`;
        }
        ctx.fillText(ch, x, y);
      }
    }

    // Update & render falling grains
    for (let i = falling.length - 1; i >= 0; i--) {
      const p = falling[i];
      p.y += p.vy;
      p.vy += 0.14;
      const groundY = height - 2 - mound[p.col] * cellH;
      if (p.y >= groundY) {
        mound[p.col] = Math.min(maxRows, mound[p.col] + (listening ? 0.58 : 0.38));
        falling.splice(i, 1);
        continue;
      }
      ctx.fillStyle = p.accent
        ? `rgba(110, 231, 183, ${0.75 * p.life})`
        : `rgba(235, 245, 240, ${0.65 * p.life})`;
      ctx.fillText(p.ch, p.x, p.y);
    }

    if (!prefersReduced) {
      requestAnimationFrame(tick);
    }
  }

  function pickStableChar(c, r, depth, f) {
    // Low-jitter deterministic shimmer so the mound feels organic & calm
    const tickSeed = Math.floor(f / (listening ? 4 : 18));
    const hash = Math.abs(Math.sin(c * 12.9898 + r * 78.233 + tickSeed * 1.37) * 43758.5453);
    const idx = Math.floor(hash);
    const pool = depth > 0.62 ? CORE_CHARS : depth > 0.28 ? MID_CHARS : DUST_CHARS;
    return pool[idx % pool.length];
  }

  function fmtTimer(sec) {
    const m = Math.floor(sec / 60);
    const s = String(sec % 60).padStart(2, "0");
    return `${m}:${s}`;
  }

  function setStatus(label, active) {
    if (statusEl) {
      statusEl.textContent = label;
      statusEl.classList.toggle("text-shimmer", Boolean(active));
    }
    if (dotEl) dotEl.classList.toggle("live", Boolean(active));
    if (micBtn) {
      micBtn.classList.toggle("is-recording", Boolean(active));
      micBtn.setAttribute("aria-pressed", active ? "true" : "false");
      micBtn.setAttribute("aria-label", active ? "Stop voice dictation" : "Start voice dictation");
    }
    form.classList.toggle("is-listening", Boolean(active));
  }

  function stopMic() {
    listening = false;
    setStatus("Ready", false);
    if (timerInterval) {
      clearInterval(timerInterval);
      timerInterval = null;
    }
    if (recognition) {
      try { recognition.stop(); } catch {}
      recognition = null;
    }
    if (micStream) {
      micStream.getTracks().forEach((t) => t.stop());
      micStream = null;
    }
    if (audioCtx) {
      try { audioCtx.close(); } catch {}
      audioCtx = null;
      analyser = null;
      freqData = null;
    }
  }

  async function startMic() {
    if (listening) {
      stopMic();
      return;
    }
    listening = true;
    elapsedSec = 0;
    if (timerEl) timerEl.textContent = "0:00";
    setStatus("Listening...", true);
    spawnGrains(14, 1.3);

    timerInterval = setInterval(() => {
      elapsedSec++;
      if (timerEl) timerEl.textContent = fmtTimer(elapsedSec);
    }, 1000);

    // Optional Web Audio analyser for real amplitude reactivity
    if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
      try {
        micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        const AC = window.AudioContext || window.webkitAudioContext;
        if (AC) {
          audioCtx = new AC();
          const src = audioCtx.createMediaStreamSource(micStream);
          analyser = audioCtx.createAnalyser();
          analyser.fftSize = 128;
          src.connect(analyser);
          freqData = new Uint8Array(analyser.frequencyBinCount);
        }
      } catch {
        // Permission denied or no mic — keep gentle fallback animation and explain cleanly
        if (statusEl) statusEl.textContent = "Mic blocked · type below";
        setTimeout(() => { if (listening) stopMic(); }, 2200);
        return;
      }
    }

    // Browser Speech-to-Text dictation directly into prompt input
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SR) {
      const baseText = input.value.trim();
      recognition = new SR();
      recognition.continuous = true;
      recognition.interimResults = true;
      recognition.lang = "en-US";
      recognition.onresult = (event) => {
        let transcript = "";
        for (let i = 0; i < event.results.length; i++) {
          transcript += event.results[i][0].transcript;
        }
        input.value = baseText ? `${baseText} ${transcript.trim()}` : transcript.trim();
        spawnGrains(6, 1.25);
      };
      recognition.onerror = () => {
        if (listening && statusEl) statusEl.textContent = "Listening (no speech API)";
      };
      recognition.onend = () => {
        if (listening) stopMic();
      };
      try { recognition.start(); } catch {}
    } else if (statusEl) {
      statusEl.textContent = "Visual mic active · type or speak";
    }
  }

  function autoResizeInput() {
    input.style.height = "auto";
    input.style.height = `${Math.min(140, Math.max(52, input.scrollHeight))}px`;
  }

  // React to typing & starter chips with falling glyph bursts + smooth auto-grow
  input.addEventListener("input", () => {
    autoResizeInput();
    lastTypeBurst = Date.now();
    spawnGrains(4, 1.0);
    if (prefersReduced) tick();
  });

  document.querySelectorAll("[data-hero-prompt]").forEach((chip) => {
    chip.addEventListener("click", () => {
      setTimeout(autoResizeInput, 0);
      lastTypeBurst = Date.now();
      spawnGrains(18, 1.4);
      if (prefersReduced) tick();
    });
  });

  if (micBtn) {
    micBtn.addEventListener("click", startMic);
  }

  form.addEventListener("submit", () => {
    if (listening) stopMic();
  });

  window.addEventListener("resize", () => {
    resize();
    if (prefersReduced) tick();
  });

  resize();
  tick();
})();
