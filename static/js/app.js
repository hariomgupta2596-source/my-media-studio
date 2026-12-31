(() => {
  "use strict";

  const prefersReducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const scrollProgress = document.getElementById("scroll-progress");
  const heroDeck = document.getElementById("hero-deck");
  const navAnchors = document.querySelectorAll(".nav-links a[href^='#']");
  let scrollTicking = false;

  function updateOnScroll() {
    const docHeight = document.documentElement.scrollHeight - window.innerHeight;
    const pct = docHeight > 0 ? Math.min(100, (window.scrollY / docHeight) * 100) : 0;
    if (scrollProgress) scrollProgress.style.width = `${pct}%`;
    if (!prefersReducedMotion && heroDeck && window.scrollY < 900) {
      const shift = window.scrollY * 0.05;
      const tiltY = -6 + window.scrollY * 0.01;
      heroDeck.style.transform = `translate3d(0, ${shift}px, 0) rotateY(${tiltY}deg) rotateX(3deg)`;
    }
    scrollTicking = false;
  }

  window.addEventListener("scroll", () => {
    if (!scrollTicking) {
      requestAnimationFrame(updateOnScroll);
      scrollTicking = true;
    }
  }, { passive: true });
  updateOnScroll();

  // Scroll-reveal animations
  const revealEls = document.querySelectorAll(".reveal, .reveal-left, .reveal-right");
  if ("IntersectionObserver" in window) {
    const obs = new IntersectionObserver((entries, observer) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add("in-view");
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.1, rootMargin: "0px 0px -30px 0px" });
    revealEls.forEach((el) => {
      if (!el.classList.contains("in-view")) obs.observe(el);
    });

    const sections = document.querySelectorAll("section[id], article[id]");
    const navObs = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        const id = `#${entry.target.id}`;
        navAnchors.forEach((a) => {
          if (!a.classList.contains("nav-cta")) {
            a.classList.toggle("active", a.getAttribute("href") === id);
          }
        });
      });
    }, { rootMargin: "-38% 0px -50% 0px" });
    sections.forEach((s) => navObs.observe(s));
    document.querySelectorAll("a[href='#features']").forEach((link) => {
      link.addEventListener("click", () => {
        document.querySelectorAll("#features .reveal, #features .reveal-left, #features .reveal-right")
          .forEach((el) => el.classList.add("in-view"));
      });
    });
  } else {
    revealEls.forEach((el) => el.classList.add("in-view"));
  }

  // Safe JSON fetch helper
  function readJsonSafe(response) {
    return response.text().then((text) => {
      try {
        return { ok: response.ok, status: response.status, data: JSON.parse(text) };
      } catch {
        return {
          ok: false,
          status: response.status,
          data: { error: `Server returned an unexpected response (HTTP ${response.status}).` },
        };
      }
    });
  }

  // Studio Tab Switcher
  const studioTabs = document.querySelectorAll(".studio-tab");
  const studioPanes = document.querySelectorAll(".studio-pane");
  function activateStudio(paneId, scrollToStudio = false) {
    studioTabs.forEach((t) => {
      const isAct = t.dataset.studio === paneId;
      t.classList.toggle("active", isAct);
      t.setAttribute("aria-selected", isAct ? "true" : "false");
    });
    studioPanes.forEach((p) => p.classList.toggle("active", p.id === paneId));
    if (paneId === "studio-library") refreshOutputsLibrary();
    if (scrollToStudio) {
      const studio = document.getElementById("studio");
      if (studio) studio.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }
  studioTabs.forEach((t) => {
    t.addEventListener("click", () => activateStudio(t.dataset.studio, false));
  });
  document.querySelectorAll("[data-jump-studio]").forEach((el) => {
    el.addEventListener("click", (e) => {
      e.preventDefault();
      activateStudio(el.dataset.jumpStudio, true);
      if (el.dataset.jumpSubtab) {
        const btn = document.querySelector(`.subtab-btn[data-subpane='${el.dataset.jumpSubtab}']`);
        if (btn) btn.click();
      }
    });
  });

  // Sub-tabs inside studios (with accessible tablist/aria-selected state)
  document.querySelectorAll(".subtabs").forEach((group) => {
    group.setAttribute("role", "tablist");
    const buttons = group.querySelectorAll(".subtab-btn");
    const container = group.parentElement;
    buttons.forEach((btn) => {
      btn.setAttribute("role", "tab");
      btn.setAttribute("aria-selected", btn.classList.contains("active") ? "true" : "false");
      btn.addEventListener("click", () => {
        buttons.forEach((b) => {
          b.classList.remove("active");
          b.setAttribute("aria-selected", "false");
        });
        btn.classList.add("active");
        btn.setAttribute("aria-selected", "true");
        const target = btn.dataset.subpane;
        container.querySelectorAll(".subpane").forEach((sp) => {
          sp.classList.toggle("active", sp.id === target);
        });
      });
    });
  });

  // Classic link/upload tabs inside Shorts Studio
  const srcTabBtns = document.querySelectorAll(".tab-btn[data-tab]");
  srcTabBtns.forEach((tb) => {
    tb.addEventListener("click", () => {
      srcTabBtns.forEach((b) => b.classList.remove("active"));
      tb.classList.add("active");
      const target = tb.dataset.tab;
      ["link-panel", "upload-panel"].forEach((id) => {
        const panel = document.getElementById(id);
        if (panel) panel.classList.toggle("hidden", id !== target);
      });
    });
  });

  // Live range slider value badges in Image/Audio studios
  document.querySelectorAll("input[type='range'][data-badge]").forEach((slider) => {
    const badge = document.getElementById(slider.dataset.badge);
    const suffix = slider.dataset.suffix || "";
    const update = () => { if (badge) badge.textContent = `${slider.value}${suffix}`; };
    slider.addEventListener("input", update);
    update();
  });

  // Shared live progress & error elements
  const progressCard = document.getElementById("progress-card");
  const progressMessage = document.getElementById("progress-message");
  const progressPercent = document.getElementById("progress-percent");
  const progressFill = document.getElementById("progress-fill");
  const liveError = document.getElementById("live-error");
  const liveResults = document.getElementById("live-results-container");
  let pollTimer = null;

  function showLiveError(msg) {
    if (!liveError) return;
    liveError.textContent = msg;
    liveError.classList.remove("hidden");
    liveError.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function clearLiveError() {
    if (liveError) {
      liveError.textContent = "";
      liveError.classList.add("hidden");
    }
    const serverErr = document.getElementById("server-error");
    if (serverErr) serverErr.classList.add("hidden");
  }

  // Shorts legacy renderer
  function renderShortsCard(jobId, sourceTitle, clips) {
    const existing = document.getElementById("shorts-results");
    if (existing) existing.remove();
    liveResults.textContent = "";

    const card = document.createElement("div");
    card.className = "card";
    card.id = "shorts-results";

    const heading = document.createElement("h3");
    heading.textContent = `Your Shorts from "${sourceTitle || "Video"}"`;
    card.appendChild(heading);

    clips.forEach((clip) => {
      const wrap = document.createElement("div");
      wrap.style.marginTop = "16px";
      const previewUrl = `/preview/${encodeURIComponent(clip.job_id)}/${encodeURIComponent(clip.filename)}`;
      const downloadUrl = `/shorts/${encodeURIComponent(clip.job_id)}/${encodeURIComponent(clip.filename)}`;

      if (clip.format === "gif" || clip.filename.endsWith(".gif")) {
        const img = document.createElement("img");
        img.className = "clip-preview";
        img.src = previewUrl;
        img.alt = clip.label;
        wrap.appendChild(img);
      } else {
        const video = document.createElement("video");
        video.controls = true;
        video.preload = "metadata";
        video.className = "clip-preview";
        const source = document.createElement("source");
        source.src = previewUrl;
        source.type = "video/mp4";
        video.appendChild(source);
        wrap.appendChild(video);
      }
      const link = document.createElement("a");
      link.className = "clip-btn";
      link.href = downloadUrl;
      link.textContent = `Download ${clip.label}`;
      wrap.appendChild(link);
      card.appendChild(wrap);
    });

    if (clips.length > 1) {
      const zip = document.createElement("a");
      zip.className = "clip-btn zip-btn";
      zip.href = `/shorts/${encodeURIComponent(jobId)}/all.zip`;
      zip.textContent = "Download All as ZIP";
      card.appendChild(zip);
    }
    liveResults.appendChild(card);
    card.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // Unified studio output renderer (video, audio, image, text/srt, transcript preview)
  function renderStudioResult(jobId, data) {
    liveResults.textContent = "";
    const card = document.createElement("div");
    card.className = "card";
    const heading = document.createElement("h3");
    heading.textContent = "Output Ready";
    card.appendChild(heading);

    if (data.summary) {
      const note = document.createElement("p");
      note.className = "success-note";
      note.textContent = data.summary;
      card.appendChild(note);
    }

    const files = data.files || [];
    const grid = document.createElement("div");
    grid.className = files.length > 1 ? "result-grid" : "";

    files.forEach((file) => {
      const tile = document.createElement("div");
      tile.className = files.length > 1 ? "result-tile" : "";
      tile.style.marginTop = files.length > 1 ? "0" : "12px";

      const inlineUrl = `/outputs/${encodeURIComponent(file.job_id)}/${encodeURIComponent(file.filename)}`;
      const dlUrl = `${inlineUrl}?dl=1`;

      if (file.kind === "video") {
        const video = document.createElement("video");
        video.controls = true;
        video.preload = "metadata";
        video.className = "clip-preview";
        const src = document.createElement("source");
        src.src = inlineUrl;
        src.type = file.mime || "video/mp4";
        video.appendChild(src);
        tile.appendChild(video);
      } else if (file.kind === "audio") {
        const audio = document.createElement("audio");
        audio.controls = true;
        audio.className = "audio-preview";
        audio.src = inlineUrl;
        tile.appendChild(audio);
      } else if (file.kind === "image") {
        const img = document.createElement("img");
        img.className = "clip-preview";
        img.src = inlineUrl;
        img.alt = file.label || file.filename;
        tile.appendChild(img);
      }

      const link = document.createElement("a");
      link.className = "clip-btn";
      link.href = dlUrl;
      link.textContent = file.label || `Download ${file.filename}`;
      tile.appendChild(link);
      grid.appendChild(tile);
    });
    card.appendChild(grid);

    if (data.transcript_preview) {
      const box = document.createElement("div");
      box.className = "transcript-box";
      box.textContent = data.transcript_preview;
      card.appendChild(box);
    }

    if (files.length > 1) {
      const zip = document.createElement("a");
      zip.className = "clip-btn zip-btn";
      zip.href = `/outputs/${encodeURIComponent(jobId)}/all.zip`;
      zip.textContent = "Download All as ZIP";
      card.appendChild(zip);
    }

    liveResults.appendChild(card);
    card.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // Recent Shorts History (localStorage)
  const HISTORY_KEY = "my_video_tool_history";
  const MAX_HISTORY = 8;

  function loadHistory() {
    try {
      const arr = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
      return Array.isArray(arr) ? arr : [];
    } catch { return []; }
  }
  function saveHistory(items) {
    try { localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, MAX_HISTORY))); } catch {}
  }
  function addHistoryEntry(entry) {
    if (!entry || !entry.job_id || !entry.shorts || !entry.shorts.length) return;
    const items = loadHistory().filter((it) => it.job_id !== entry.job_id);
    items.unshift({
      job_id: entry.job_id,
      source_title: entry.source_title || "Video",
      shorts: entry.shorts,
      created_at: entry.created_at || Date.now(),
    });
    saveHistory(items);
    renderHistory();
  }
  function formatAgo(ts) {
    const mins = Math.max(0, Math.floor((Date.now() - ts) / 60000));
    if (mins < 1) return "just now";
    if (mins < 60) return `${mins}m ago`;
    return `${Math.floor(mins / 60)}h ago`;
  }
  function renderHistory() {
    const card = document.getElementById("history-card");
    const list = document.getElementById("history-list");
    if (!card || !list) return;
    const items = loadHistory();
    list.textContent = "";
    if (!items.length) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    items.forEach((item) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "history-btn";
      const title = document.createElement("span");
      title.className = "chapter-title";
      title.textContent = `${item.source_title} (${item.shorts.length} ${item.shorts.length === 1 ? "clip" : "clips"})`;
      const meta = document.createElement("span");
      meta.className = "history-meta";
      meta.textContent = formatAgo(item.created_at);
      btn.appendChild(title);
      btn.appendChild(meta);
      btn.addEventListener("click", () => {
        clearLiveError();
        const first = item.shorts[0];
        fetch(`/shorts/${encodeURIComponent(item.job_id)}/${encodeURIComponent(first.filename)}`, { method: "HEAD" })
          .then((r) => {
            if (!r.ok) {
              showLiveError("Those clips have expired and been cleaned up.");
              saveHistory(loadHistory().filter((it) => it.job_id !== item.job_id));
              renderHistory();
              return;
            }
            renderShortsCard(item.job_id, item.source_title, item.shorts);
          })
          .catch(() => showLiveError("Could not load saved clips."));
      });
      list.appendChild(btn);
    });
  }
  const clearHistoryBtn = document.getElementById("clear-history-btn");
  if (clearHistoryBtn) {
    clearHistoryBtn.addEventListener("click", () => { saveHistory([]); renderHistory(); });
  }

  // Polling & Async Form Submission
  const asyncForms = document.querySelectorAll("form[data-async-endpoint]");
  const submitButtons = [];

  function setAsyncButtonsDisabled(disabled) {
    asyncForms.forEach((f) => {
      const b = f.querySelector("button[type='submit']");
      if (!b) return;
      b.disabled = disabled;
      if (!disabled && b.dataset.origText) b.textContent = b.dataset.origText;
    });
  }

  function pollJob(jobId, mode) {
    if (pollTimer) clearTimeout(pollTimer);
    fetch(`/job-status/${encodeURIComponent(jobId)}`)
      .then(readJsonSafe)
      .then(({ ok, data }) => {
        if (!ok) {
          progressCard.classList.remove("visible");
          showLiveError(data.error || "Could not check job status.");
          setAsyncButtonsDisabled(false);
          return;
        }
        const pct = Math.max(0, Math.min(100, data.progress || 0));
        progressFill.style.width = `${pct}%`;
        progressPercent.textContent = `${pct}%`;
        progressMessage.textContent = data.message || "Working...";

        if (data.status === "done") {
          progressCard.classList.remove("visible");
          if (mode === "shorts" || data.shorts) {
            renderShortsCard(jobId, data.source_title, data.shorts || []);
            addHistoryEntry({ job_id: jobId, source_title: data.source_title, shorts: data.shorts || [], created_at: Date.now() });
          } else {
            renderStudioResult(jobId, data);
          }
          setAsyncButtonsDisabled(false);
        } else if (data.status === "error") {
          progressCard.classList.remove("visible");
          showLiveError(data.error || "Job failed.");
          setAsyncButtonsDisabled(false);
        } else {
          pollTimer = setTimeout(() => pollJob(jobId, mode), 450);
        }
      })
      .catch(() => {
        progressCard.classList.remove("visible");
        showLiveError("Lost connection while checking progress.");
        setAsyncButtonsDisabled(false);
      });
  }

  document.querySelectorAll("form").forEach((form) => {
    const btn = form.querySelector("button[type='submit']");
    if (btn) {
      btn.dataset.origText = btn.textContent;
      submitButtons.push({ btn, text: btn.textContent });
    }
    const asyncEndpoint = form.dataset.asyncEndpoint;
    if (asyncEndpoint) {
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        clearLiveError();
        setAsyncButtonsDisabled(true);
        if (btn) btn.textContent = "Working...";
        progressFill.style.width = "3%";
        progressPercent.textContent = "3%";
        progressMessage.textContent = "Starting job...";
        progressCard.classList.add("visible");
        progressCard.scrollIntoView({ behavior: "smooth", block: "nearest" });

        const mode = form.dataset.jobMode || "studio";
        fetch(asyncEndpoint, { method: "POST", body: new FormData(form) })
          .then(readJsonSafe)
          .then(({ ok, data }) => {
            if (!ok || !data.job_id) {
              progressCard.classList.remove("visible");
              showLiveError(data.error || "Could not start job.");
              setAsyncButtonsDisabled(false);
              return;
            }
            pollJob(data.job_id, mode);
          })
          .catch(() => {
            progressCard.classList.remove("visible");
            showLiveError("Network error while starting job.");
            setAsyncButtonsDisabled(false);
          });
      });
      return;
    }
    form.addEventListener("submit", () => {
      if (!btn) return;
      const action = form.getAttribute("action");
      const orig = btn.textContent;
      if (["/download", "/download-thumbnail", "/download-subtitles"].includes(action)) {
        btn.textContent = "Downloading...";
        setTimeout(() => { btn.textContent = orig; }, 3500);
      } else {
        btn.textContent = "Working, please wait...";
        btn.disabled = true;
      }
    });
  });

  window.addEventListener("pageshow", () => {
    submitButtons.forEach(({ btn, text }) => { btn.textContent = text; btn.disabled = false; });
  });

  // Dual-handle range slider & chapter picker
  const startInput = document.getElementById("start_time");
  const endInput = document.getElementById("end_time");
  const rangeBox = document.getElementById("range-box");
  const rangeStart = document.getElementById("range-start");
  const rangeEnd = document.getElementById("range-end");
  const rangeFill = document.getElementById("range-fill");
  const rangeStartLabel = document.getElementById("range-start-label");
  const rangeEndLabel = document.getElementById("range-end-label");
  const rangeSelectedLabel = document.getElementById("range-selected-label");
  const outputSelect = document.getElementById("output_format");
  const gifHint = document.getElementById("gif-hint");
  const customCcCheck = document.getElementById("custom_burn_captions");
  const customCcRow = document.getElementById("custom-cc-row");

  function fmtTime(sec) {
    sec = Math.max(0, Math.floor(sec));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }
  function parseTimeInput(raw) {
    const val = (raw || "").trim();
    if (!val) return null;
    const parts = val.split(":");
    if (parts.length > 3 || parts.some((p) => !/^\d+$/.test(p))) return null;
    const nums = parts.map(Number);
    if (nums.length === 1) return nums[0];
    if (nums.length === 2) return nums[0] * 60 + nums[1];
    return nums[0] * 3600 + nums[1] * 60 + nums[2];
  }
  function updateRangeUI(writeInputs = false) {
    if (!rangeBox || !rangeStart || !rangeEnd) return;
    const total = Number(rangeBox.dataset.duration) || 1;
    const s = Number(rangeStart.value);
    const e = Number(rangeEnd.value);
    const len = Math.max(0, e - s);
    rangeFill.style.left = `${(s / total) * 100}%`;
    rangeFill.style.width = `${Math.max(0, ((e - s) / total) * 100)}%`;
    rangeStartLabel.textContent = fmtTime(s);
    rangeEndLabel.textContent = fmtTime(e);
    const isGif = outputSelect && outputSelect.value === "gif";
    const overGif = isGif && len > 30;
    rangeSelectedLabel.textContent = overGif ? `Selected: ${len}s (max 30s for GIF)` : `Selected: ${len}s`;
    rangeSelectedLabel.classList.toggle("over-limit", overGif);
    if (writeInputs) {
      if (startInput) startInput.value = fmtTime(s);
      if (endInput) endInput.value = fmtTime(e);
    }
  }
  if (rangeBox && rangeStart && rangeEnd) {
    rangeStart.addEventListener("input", () => {
      const e = Number(rangeEnd.value);
      if (Number(rangeStart.value) >= e) rangeStart.value = Math.max(0, e - 1);
      updateRangeUI(true);
    });
    rangeEnd.addEventListener("input", () => {
      const s = Number(rangeStart.value);
      if (Number(rangeEnd.value) <= s) rangeEnd.value = Math.min(Number(rangeBox.dataset.duration), s + 1);
      updateRangeUI(true);
    });
    const syncFromInputs = () => {
      const total = Number(rangeBox.dataset.duration) || 1;
      const s = parseTimeInput(startInput && startInput.value);
      const e = parseTimeInput(endInput && endInput.value);
      if (s !== null) rangeStart.value = Math.max(0, Math.min(total - 1, s));
      if (e !== null) rangeEnd.value = Math.max(Number(rangeStart.value) + 1, Math.min(total, e));
      updateRangeUI(false);
    };
    if (startInput) startInput.addEventListener("input", syncFromInputs);
    if (endInput) endInput.addEventListener("input", syncFromInputs);
    updateRangeUI(true);
  }
  document.querySelectorAll(".chapter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!startInput || !endInput) return;
      startInput.value = btn.dataset.start;
      endInput.value = btn.dataset.end;
      document.querySelectorAll(".chapter-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      if (rangeBox && rangeStart && rangeEnd) {
        const total = Number(rangeBox.dataset.duration) || 1;
        const s = parseTimeInput(btn.dataset.start);
        const e = parseTimeInput(btn.dataset.end);
        if (s !== null && e !== null) {
          rangeStart.value = Math.max(0, Math.min(total - 1, s));
          rangeEnd.value = Math.max(Number(rangeStart.value) + 1, Math.min(total, e));
          updateRangeUI(false);
        }
      }
      endInput.focus();
    });
  });
  if (outputSelect && gifHint) {
    outputSelect.addEventListener("change", () => {
      const isGif = outputSelect.value === "gif";
      gifHint.classList.toggle("hidden", !isGif);
      if (customCcCheck && customCcRow) {
        customCcCheck.disabled = isGif;
        if (isGif) customCcCheck.checked = false;
        customCcRow.style.opacity = isGif ? "0.45" : "";
      }
      updateRangeUI(false);
    });
  }

  // Outputs Library
  function refreshOutputsLibrary() {
    const listEl = document.getElementById("outputs-library-list");
    if (!listEl) return;
    listEl.innerHTML = "";
    const loading = document.createElement("p");
    loading.className = "muted";
    loading.textContent = "Loading generated files...";
    listEl.appendChild(loading);

    fetch("/api/outputs")
      .then(readJsonSafe)
      .then(({ ok, data }) => {
        listEl.textContent = "";
        const items = (ok && data.items) || [];
        if (!items.length) {
          const empty = document.createElement("p");
          empty.className = "muted";
          empty.textContent = "No generated outputs yet. Run any tool in Video, Audio, or Image Lab and it will appear here.";
          listEl.appendChild(empty);
          return;
        }
        items.forEach((item) => {
          const wrap = document.createElement("div");
          wrap.className = "output-item";
          const head = document.createElement("div");
          head.className = "output-item-head";
          const left = document.createElement("div");
          const b = document.createElement("span");
          b.className = "badge";
          b.textContent = item.category || "Output";
          const title = document.createElement("div");
          title.style.fontWeight = "600";
          title.textContent = item.title || item.job_id;
          left.appendChild(b);
          left.appendChild(title);

          const del = document.createElement("button");
          del.type = "button";
          del.className = "btn-inline btn-danger";
          del.textContent = "Delete";
          del.addEventListener("click", () => {
            fetch(`/api/outputs/${encodeURIComponent(item.job_id)}`, { method: "DELETE" })
              .then(() => refreshOutputsLibrary());
          });
          head.appendChild(left);
          head.appendChild(del);
          wrap.appendChild(head);

          const actions = document.createElement("div");
          actions.className = "output-actions";
          (item.files || []).forEach((f) => {
            const a = document.createElement("a");
            a.className = "clip-btn";
            a.href = `/outputs/${encodeURIComponent(item.job_id)}/${encodeURIComponent(f.filename)}?dl=1`;
            a.textContent = f.label || f.filename;
            actions.appendChild(a);
          });
          if ((item.files || []).length > 1) {
            const z = document.createElement("a");
            z.className = "clip-btn zip-btn";
            z.href = `/outputs/${encodeURIComponent(item.job_id)}/all.zip`;
            z.textContent = "ZIP";
            actions.appendChild(z);
          }
          wrap.appendChild(actions);
          listEl.appendChild(wrap);
        });
      })
      .catch(() => {
        listEl.textContent = "Could not load outputs library.";
      });
  }
  const refreshBtn = document.getElementById("refresh-library-btn");
  if (refreshBtn) refreshBtn.addEventListener("click", refreshOutputsLibrary);

  // Skills Hub: Prompt Builder + SAM Launcher
  const skillForm = document.getElementById("skill-prompt-form");
  const skillOut = document.getElementById("skill-prompt-output");
  if (skillForm && skillOut) {
    skillForm.addEventListener("submit", (e) => {
      e.preventDefault();
      fetch("/api/skills/prompt", { method: "POST", body: new FormData(skillForm) })
        .then(readJsonSafe)
        .then(({ ok, data }) => {
          if (!ok) { showLiveError(data.error || "Could not build prompt."); return; }
          skillOut.textContent = "";
          const h = document.createElement("h4");
          h.textContent = data.title || "Generated Brief";
          const cmd = document.createElement("div");
          cmd.className = "transcript-box";
          cmd.textContent = `Command / Pipeline:\n${data.command}\n\nPrompt:\n${data.prompt}`;
          const copyBtn = document.createElement("button");
          copyBtn.type = "button";
          copyBtn.className = "btn-emerald";
          copyBtn.textContent = "Copy Prompt to Clipboard";
          copyBtn.addEventListener("click", () => {
            navigator.clipboard?.writeText(data.prompt || "").then(() => {
              copyBtn.textContent = "Copied!";
              setTimeout(() => { copyBtn.textContent = "Copy Prompt to Clipboard"; }, 2000);
            });
          });
          skillOut.appendChild(h);
          skillOut.appendChild(cmd);
          skillOut.appendChild(copyBtn);
          skillOut.classList.remove("hidden");
        });
    });
  }
  const launchSamBtn = document.getElementById("launch-sam-btn");
  if (launchSamBtn) {
    launchSamBtn.addEventListener("click", () => {
      launchSamBtn.disabled = true;
      launchSamBtn.textContent = "Launching SAM...";
      fetch("/api/skills/launch-sam", { method: "POST" })
        .then(readJsonSafe)
        .then(({ ok, data }) => {
          if (!ok) showLiveError(data.error || "Could not launch SAM.");
          else launchSamBtn.textContent = "SAM Launched!";
          setTimeout(() => { launchSamBtn.disabled = false; launchSamBtn.textContent = "Launch SAM Desktop App"; }, 2500);
        })
        .catch(() => {
          showLiveError("Could not launch SAM.");
          launchSamBtn.disabled = false;
          launchSamBtn.textContent = "Launch SAM Desktop App";
        });
    });
  }

  // ============================================================
  // Higgsfield-Style Studio AI Agent (Per-User Gemini Account)
  // ============================================================
  const agentConnectBox = document.getElementById("agent-connect-box");
  const agentConnectedBox = document.getElementById("agent-connected-box");
  const agentKeyInput = document.getElementById("agent-api-key");
  const agentConnectBtn = document.getElementById("agent-connect-btn");
  const agentDisconnectBtn = document.getElementById("agent-disconnect-btn");
  const agentMaskedKey = document.getElementById("agent-masked-key");
  const agentModelSelect = document.getElementById("agent-model-select");
  const agentNewChatBtn = document.getElementById("agent-new-chat-btn");
  const agentMessages = document.getElementById("agent-messages");
  const agentInput = document.getElementById("agent-input");
  const agentSendBtn = document.getElementById("agent-send-btn");
  const agentAttachBtn = document.getElementById("agent-attach-btn");
  const agentFileInput = document.getElementById("agent-file-input");
  const agentAttachStrip = document.getElementById("agent-attach-strip");

  let agentPrevInteractionId = null;
  let agentAttachments = [];

  function setAgentConnectedUI(connected, maskedKey, models) {
    if (!agentConnectBox || !agentConnectedBox) return;
    agentConnectBox.classList.toggle("hidden", connected);
    agentConnectedBox.classList.toggle("hidden", !connected);
    if (agentMaskedKey && maskedKey) agentMaskedKey.textContent = `Connected · ${maskedKey}`;
    if (agentModelSelect && Array.isArray(models) && models.length) {
      const prev = agentModelSelect.value;
      agentModelSelect.textContent = "";
      models.forEach((m) => {
        const opt = document.createElement("option");
        opt.value = m.id;
        opt.textContent = m.label || m.id;
        agentModelSelect.appendChild(opt);
      });
      if ([...agentModelSelect.options].some((o) => o.value === prev)) agentModelSelect.value = prev;
    }
  }

  function appendAgentBubble(role, text) {
    if (!agentMessages) return null;
    const div = document.createElement("div");
    div.className = `chat-msg ${role}`;
    div.textContent = text;
    agentMessages.appendChild(div);
    agentMessages.scrollTop = agentMessages.scrollHeight;
    return div;
  }

  function renderAgentAttachments() {
    if (!agentAttachStrip) return;
    agentAttachStrip.textContent = "";
    agentAttachStrip.classList.toggle("hidden", !agentAttachments.length);
    agentAttachments.forEach((att, idx) => {
      const chip = document.createElement("span");
      chip.className = "attach-chip";
      chip.textContent = `${att.kind.toUpperCase()}: ${att.name} (${att.size})`;
      const rm = document.createElement("button");
      rm.type = "button";
      rm.textContent = "×";
      rm.addEventListener("click", () => {
        agentAttachments.splice(idx, 1);
        renderAgentAttachments();
      });
      chip.appendChild(rm);
      agentAttachStrip.appendChild(chip);
    });
  }

  function renderInlineToolJob(parentBubble, ev) {
    const card = document.createElement("div");
    card.className = "chat-tool-card";
    const head = document.createElement("div");
    head.className = "chat-tool-head";
    const title = document.createElement("span");
    title.textContent = ev.label || ev.tool;
    const pct = document.createElement("span");
    pct.textContent = ev.status === "started" ? "0%" : ev.status;
    head.appendChild(title);
    head.appendChild(pct);
    card.appendChild(head);
    parentBubble.appendChild(card);
    agentMessages.scrollTop = agentMessages.scrollHeight;

    if (!ev.job_id) return;

    const track = document.createElement("div");
    track.className = "progress-track";
    const fill = document.createElement("div");
    fill.className = "progress-fill";
    fill.style.width = "4%";
    track.appendChild(fill);
    card.appendChild(track);

    const statusLine = document.createElement("p");
    statusLine.className = "muted";
    statusLine.textContent = "Working in studio...";
    card.appendChild(statusLine);

    const pollInline = () => {
      fetch(`/job-status/${encodeURIComponent(ev.job_id)}`)
        .then(readJsonSafe)
        .then(({ ok, data }) => {
          if (!ok) {
            statusLine.textContent = data.error || "Could not check job status.";
            pct.textContent = "Error";
            return;
          }
          const p = Math.max(0, Math.min(100, data.progress || 0));
          fill.style.width = `${p}%`;
          pct.textContent = `${p}%`;
          statusLine.textContent = data.message || "Working...";

          if (data.status === "done") {
            track.remove();
            pct.textContent = "Done";
            statusLine.textContent = data.summary || "Completed!";
            const shorts = data.shorts || [];
            const files = data.files || [];

            if (shorts.length) {
              shorts.forEach((cl) => {
                const pUrl = `/preview/${encodeURIComponent(cl.job_id)}/${encodeURIComponent(cl.filename)}`;
                const dUrl = `/shorts/${encodeURIComponent(cl.job_id)}/${encodeURIComponent(cl.filename)}`;
                if (cl.format === "gif" || cl.filename.endsWith(".gif")) {
                  const im = document.createElement("img");
                  im.className = "clip-preview";
                  im.src = pUrl;
                  im.alt = cl.label;
                  card.appendChild(im);
                } else {
                  const v = document.createElement("video");
                  v.controls = true;
                  v.preload = "metadata";
                  v.className = "clip-preview";
                  v.src = pUrl;
                  card.appendChild(v);
                }
                const a = document.createElement("a");
                a.className = "clip-btn";
                a.href = dUrl;
                a.textContent = `Download ${cl.label}`;
                card.appendChild(a);
              });
              if (shorts.length > 1) {
                const z = document.createElement("a");
                z.className = "clip-btn zip-btn";
                z.href = `/shorts/${encodeURIComponent(ev.job_id)}/all.zip`;
                z.textContent = "Download All as ZIP";
                card.appendChild(z);
              }
            } else {
              files.forEach((fl) => {
                const iUrl = `/outputs/${encodeURIComponent(fl.job_id)}/${encodeURIComponent(fl.filename)}`;
                if (fl.kind === "video") {
                  const v = document.createElement("video");
                  v.controls = true;
                  v.preload = "metadata";
                  v.className = "clip-preview";
                  v.src = iUrl;
                  card.appendChild(v);
                } else if (fl.kind === "audio") {
                  const au = document.createElement("audio");
                  au.controls = true;
                  au.className = "audio-preview";
                  au.src = iUrl;
                  card.appendChild(au);
                } else if (fl.kind === "image") {
                  const im = document.createElement("img");
                  im.className = "clip-preview";
                  im.src = iUrl;
                  im.alt = fl.label || fl.filename;
                  card.appendChild(im);
                }
                const a = document.createElement("a");
                a.className = "clip-btn";
                a.href = `${iUrl}?dl=1`;
                a.textContent = fl.label || `Download ${fl.filename}`;
                card.appendChild(a);
              });
              if (data.transcript_preview) {
                const tb = document.createElement("div");
                tb.className = "transcript-box";
                tb.textContent = data.transcript_preview;
                card.appendChild(tb);
              }
              if (files.length > 1) {
                const z = document.createElement("a");
                z.className = "clip-btn zip-btn";
                z.href = `/outputs/${encodeURIComponent(ev.job_id)}/all.zip`;
                z.textContent = "Download All as ZIP";
                card.appendChild(z);
              }
            }
            agentMessages.scrollTop = agentMessages.scrollHeight;
          } else if (data.status === "error") {
            track.remove();
            pct.textContent = "Failed";
            statusLine.textContent = data.error || "Job failed.";
          } else {
            setTimeout(pollInline, 600);
          }
        })
        .catch(() => {
          statusLine.textContent = "Lost connection while polling job.";
        });
    };
    setTimeout(pollInline, 450);
  }

  if (agentConnectBtn && agentKeyInput) {
    agentConnectBtn.addEventListener("click", () => {
      const key = agentKeyInput.value.trim();
      if (!key) { showLiveError("Paste your Google Gemini API key first."); return; }
      clearLiveError();
      agentConnectBtn.disabled = true;
      agentConnectBtn.textContent = "Verifying...";
      fetch("/api/agent/connect", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ api_key: key }),
      })
        .then(readJsonSafe)
        .then(({ ok, data }) => {
          agentConnectBtn.disabled = false;
          agentConnectBtn.textContent = "Connect Gemini";
          if (!ok) { showLiveError(data.error || "Could not connect Gemini account."); return; }
          agentKeyInput.value = "";
          setAgentConnectedUI(true, data.masked_key, data.models);
          appendAgentBubble("assistant", `Connected to your Google Gemini account (${data.masked_key}). Tell me what you want to create, edit, cut, or generate!`);
        })
        .catch(() => {
          agentConnectBtn.disabled = false;
          agentConnectBtn.textContent = "Connect Gemini";
          showLiveError("Network error connecting to Gemini.");
        });
    });
  }

  if (agentDisconnectBtn) {
    agentDisconnectBtn.addEventListener("click", () => {
      fetch("/api/agent/disconnect", { method: "POST" }).then(() => {
        agentPrevInteractionId = null;
        setAgentConnectedUI(false, "", null);
        appendAgentBubble("assistant", "Disconnected your Gemini account from this session.");
      });
    });
  }

  if (agentNewChatBtn) {
    agentNewChatBtn.addEventListener("click", () => {
      agentPrevInteractionId = null;
      agentAttachments = [];
      renderAgentAttachments();
      if (agentMessages) {
        agentMessages.textContent = "";
        appendAgentBubble("assistant", "Started a fresh session. Ask me to generate AI images/videos, slice Shorts, auto-cut silences, create voiceovers, transcribe audio, or design thumbnails!");
      }
    });
  }

  if (agentAttachBtn && agentFileInput) {
    agentAttachBtn.addEventListener("click", () => agentFileInput.click());
    agentFileInput.addEventListener("change", () => {
      if (!agentFileInput.files || !agentFileInput.files.length) return;
      const fd = new FormData();
      Array.from(agentFileInput.files).forEach((f) => fd.append("files", f));
      agentAttachBtn.disabled = true;
      fetch("/api/agent/upload", { method: "POST", body: fd })
        .then(readJsonSafe)
        .then(({ ok, data }) => {
          agentAttachBtn.disabled = false;
          agentFileInput.value = "";
          if (!ok) { showLiveError(data.error || "Could not attach file."); return; }
          agentAttachments.push(...(data.files || []));
          renderAgentAttachments();
        })
        .catch(() => {
          agentAttachBtn.disabled = false;
          showLiveError("Network error uploading attachment.");
        });
    });
  }

  function sendAgentMessage(overrideText) {
    if (!agentInput || !agentSendBtn) return;
    const text = (overrideText !== undefined ? overrideText : agentInput.value).trim();
    if (!text) return;
    clearLiveError();
    if (overrideText === undefined) agentInput.value = "";

    const attachedSnap = [...agentAttachments];
    const displayMsg = attachedSnap.length
      ? `${text}\n[Attached: ${attachedSnap.map((a) => a.name).join(", ")}]`
      : text;
    appendAgentBubble("user", displayMsg);
    const thinking = appendAgentBubble("assistant", "Thinking & preparing studio tools...");
    agentSendBtn.disabled = true;

    fetch("/api/agent/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: text,
        model: agentModelSelect ? agentModelSelect.value : "gemini-3.8-flash",
        previous_interaction_id: agentPrevInteractionId,
        attachments: attachedSnap,
      }),
    })
      .then(readJsonSafe)
      .then(({ ok, data }) => {
        agentSendBtn.disabled = false;
        if (!ok) {
          thinking.className = "chat-msg error";
          thinking.textContent = data.error || "Agent request failed.";
          // Preserve user input on failed submit (ui-ux-pro-max UX guideline)
          if (overrideText === undefined && !agentInput.value) agentInput.value = text;
          return;
        }
        if (data.interaction_id) agentPrevInteractionId = data.interaction_id;
        thinking.textContent = data.reply || "Done!";
        (data.tool_events || []).forEach((ev) => renderInlineToolJob(thinking, ev));
        agentAttachments = [];
        renderAgentAttachments();
      })
      .catch(() => {
        agentSendBtn.disabled = false;
        thinking.className = "chat-msg error";
        thinking.textContent = "Network error communicating with Studio Agent.";
      });
  }

  if (agentSendBtn && agentInput) {
    agentSendBtn.addEventListener("click", () => sendAgentMessage());
    agentInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendAgentMessage();
      }
    });
  }

  document.querySelectorAll(".starter-btn").forEach((b) => {
    b.addEventListener("click", () => {
      if (!agentInput) return;
      agentInput.value = b.dataset.prompt || "";
      agentInput.focus();
    });
  });

  // ============================================================
  // Google Sign-In Modal, Profile & Persistent Settings
  // ============================================================
  const authModal = document.getElementById("auth-modal");
  const authModalClose = document.getElementById("auth-modal-close");
  const modalOpenAcctBtn = document.getElementById("modal-open-account-btn");
  const accountToast = document.getElementById("account-toast");

  function showAccountToast(msg) {
    if (!accountToast) return;
    accountToast.textContent = msg;
    accountToast.classList.remove("hidden");
    setTimeout(() => accountToast.classList.add("hidden"), 3500);
  }

  function closeAuthModal() {
    if (authModal) authModal.classList.add("hidden");
  }
  document.querySelectorAll("[data-open-auth]").forEach((el) => {
    el.addEventListener("click", () => {
      if (authModal) authModal.classList.remove("hidden");
    });
  });
  if (authModalClose) authModalClose.addEventListener("click", closeAuthModal);
  if (authModal) {
    authModal.addEventListener("click", (e) => {
      if (e.target === authModal) closeAuthModal();
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeAuthModal();
  });
  if (modalOpenAcctBtn) {
    modalOpenAcctBtn.addEventListener("click", () => {
      closeAuthModal();
      activateStudio("studio-account", true);
    });
  }

  // Apply saved settings across studio inputs automatically
  function applyUserSettings(settings) {
    if (!settings) return;
    if (settings.accent_theme) document.body.dataset.theme = settings.accent_theme;
    document.body.classList.toggle("force-reduced-motion", Boolean(settings.reduced_motion));
    const aspectSel = document.getElementById("aspect");
    const customAspectSel = document.getElementById("custom_aspect");
    const clipLenSel = document.getElementById("clip_length");
    const qualitySel = document.getElementById("quality");
    if (aspectSel && settings.default_aspect) aspectSel.value = settings.default_aspect;
    if (customAspectSel && settings.default_aspect) customAspectSel.value = settings.default_aspect;
    if (clipLenSel && settings.default_clip_length) clipLenSel.value = String(settings.default_clip_length);
    if (qualitySel && settings.default_quality) qualitySel.value = settings.default_quality;
    if (agentModelSelect && settings.default_model) {
      if ([...agentModelSelect.options].some((o) => o.value === settings.default_model)) {
        agentModelSelect.value = settings.default_model;
      }
    }
    if (settings.default_caption_burn) {
      document.querySelectorAll("input[name='burn_captions']").forEach((cb) => {
        if (!cb.disabled) cb.checked = true;
      });
    }
  }

  // Local profile sign-in
  const localLoginForm = document.getElementById("local-login-form");
  if (localLoginForm) {
    localLoginForm.addEventListener("submit", (e) => {
      e.preventDefault();
      clearLiveError();
      const fd = new FormData(localLoginForm);
      fetch("/auth/local/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: fd.get("name"), email: fd.get("email") }),
      })
        .then(readJsonSafe)
        .then(({ ok, data }) => {
          if (!ok) { showLiveError(data.error || "Sign-in failed."); return; }
          window.location.href = "/?auth_view=1#studio";
        })
        .catch(() => showLiveError("Network error while signing in."));
    });
  }

  // Profile name update
  const profileForm = document.getElementById("profile-update-form");
  if (profileForm) {
    profileForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const nameVal = (document.getElementById("profile-name-input") || {}).value || "";
      fetch("/api/account/profile", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: nameVal }),
      })
        .then(readJsonSafe)
        .then(({ ok, data }) => {
          if (!ok) { showLiveError(data.error || "Could not update profile."); return; }
          showAccountToast("Profile name saved!");
          setTimeout(() => window.location.reload(), 650);
        });
    });
  }

  // Change / set account password
  const passwordForm = document.getElementById("password-change-form");
  if (passwordForm) {
    passwordForm.addEventListener("submit", (e) => {
      e.preventDefault();
      clearLiveError();
      const fd = new FormData(passwordForm);
      fetch("/api/account/password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          current_password: fd.get("current_password") || "",
          new_password: fd.get("new_password") || "",
        }),
      })
        .then(readJsonSafe)
        .then(({ ok, data }) => {
          if (!ok) { showLiveError(data.error || "Could not update password."); return; }
          passwordForm.reset();
          showAccountToast("Password updated!");
          setTimeout(() => window.location.reload(), 650);
        })
        .catch(() => showLiveError("Network error while updating password."));
    });
  }

  // Live theme swatch preview inside Settings
  const themeInput = document.getElementById("set_theme_input");
  const themeSwatches = document.querySelectorAll(".theme-swatch[data-theme-pick]");
  themeSwatches.forEach((sw) => {
    sw.addEventListener("click", () => {
      const theme = sw.dataset.themePick;
      themeSwatches.forEach((b) => b.classList.remove("active"));
      sw.classList.add("active");
      if (themeInput) themeInput.value = theme;
      document.body.dataset.theme = theme;
    });
  });

  // Save Studio Preferences
  const settingsForm = document.getElementById("settings-form");
  if (settingsForm) {
    settingsForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const fd = new FormData(settingsForm);
      const payload = {
        default_aspect: fd.get("default_aspect"),
        default_clip_length: Number(fd.get("default_clip_length") || 30),
        default_quality: fd.get("default_quality"),
        default_model: fd.get("default_model"),
        default_tts_voice: fd.get("default_tts_voice"),
        default_language: fd.get("default_language"),
        accent_theme: fd.get("accent_theme"),
        default_caption_burn: fd.has("default_caption_burn"),
        default_lufs: fd.has("default_lufs"),
        auto_scroll_results: fd.has("auto_scroll_results"),
        reduced_motion: fd.has("reduced_motion"),
      };
      fetch("/api/account/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      })
        .then(readJsonSafe)
        .then(({ ok, data }) => {
          if (!ok) { showLiveError(data.error || "Could not save settings."); return; }
          applyUserSettings(data.settings);
          showAccountToast("Studio settings saved to your account!");
        });
    });
  }

  // Save / delete personal encrypted Gemini API key on profile
  const acctGeminiForm = document.getElementById("acct-gemini-form");
  if (acctGeminiForm) {
    acctGeminiForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const input = document.getElementById("acct-gemini-input");
      const key = input ? input.value.trim() : "";
      if (!key) { showLiveError("Paste your Google Gemini API key first."); return; }
      fetch("/api/account/gemini-key", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ api_key: key }),
      })
        .then(readJsonSafe)
        .then(({ ok, data }) => {
          if (!ok) { showLiveError(data.error || "Could not save Gemini key."); return; }
          if (input) input.value = "";
          setAgentConnectedUI(true, data.masked_key, data.models);
          showAccountToast(`Gemini key verified & encrypted (${data.masked_key}).`);
          setTimeout(() => window.location.reload(), 800);
        });
    });
  }
  const acctGeminiDelBtn = document.getElementById("acct-gemini-delete-btn");
  if (acctGeminiDelBtn) {
    acctGeminiDelBtn.addEventListener("click", () => {
      fetch("/api/account/gemini-key", { method: "DELETE" })
        .then(readJsonSafe)
        .then(({ ok }) => {
          if (!ok) return;
          setAgentConnectedUI(false, "", null);
          showAccountToast("Removed saved Gemini API key.");
          setTimeout(() => window.location.reload(), 650);
        });
    });
  }

  // Logout & Export Settings & Delete Account
  const logoutBtn = document.getElementById("logout-btn");
  if (logoutBtn) {
    logoutBtn.addEventListener("click", () => {
      fetch("/auth/logout", { method: "POST" }).then(() => { window.location.href = "/"; });
    });
  }
  const exportSettingsBtn = document.getElementById("export-settings-btn");
  if (exportSettingsBtn) {
    exportSettingsBtn.addEventListener("click", () => {
      fetch("/api/account/me")
        .then(readJsonSafe)
        .then(({ ok, data }) => {
          if (!ok) return;
          const blob = new Blob([JSON.stringify({ user: data.user, settings: data.settings }, null, 2)], { type: "application/json" });
          const a = document.createElement("a");
          a.href = URL.createObjectURL(blob);
          a.download = "my-media-studio-settings.json";
          a.click();
          URL.revokeObjectURL(a.href);
        });
    });
  }
  const deleteAccountBtn = document.getElementById("delete-account-btn");
  if (deleteAccountBtn) {
    deleteAccountBtn.addEventListener("click", () => {
      if (!window.confirm("Delete your profile, saved settings, and encrypted Gemini key?")) return;
      fetch("/api/account/me", { method: "DELETE" }).then(() => { window.location.href = "/"; });
    });
  }

  // Initial state from server data-* attributes (ZERO Jinja inside JS!)
  const initialState = document.getElementById("initial-state");
  const activePage = initialState ? initialState.dataset.activePage : "";
  if (initialState && initialState.dataset.userSettings) {
    try { applyUserSettings(JSON.parse(initialState.dataset.userSettings)); } catch {}
  }
  if (initialState && initialState.dataset.openAccount === "1") {
    activateStudio("studio-account", true);
  }
  if (initialState && initialState.dataset.jobId && initialState.dataset.shorts) {
    try {
      addHistoryEntry({
        job_id: initialState.dataset.jobId,
        source_title: initialState.dataset.sourceTitle || "Video",
        shorts: JSON.parse(initialState.dataset.shorts),
        created_at: Date.now(),
      });
    } catch {}
  }
  renderHistory();

  // Auto-load library items on dedicated /library page
  if (activePage === "library") {
    refreshOutputsLibrary();
  }

  // Prefill prompt on /agent when launched from the home page hero box
  if (activePage === "agent" && agentInput) {
    try {
      const pendingPrompt = sessionStorage.getItem("mms_pending_agent_prompt");
      if (pendingPrompt) {
        agentInput.value = pendingPrompt;
        agentInput.focus();
        sessionStorage.removeItem("mms_pending_agent_prompt");
      }
    } catch {}
  }

  // Landing page Hero prompt launcher -> /agent
  const heroAgentForm = document.getElementById("hero-agent-form");
  const heroAgentPrompt = document.getElementById("hero-agent-prompt");
  if (heroAgentForm && heroAgentPrompt) {
    document.querySelectorAll("[data-hero-prompt]").forEach((chip) => {
      chip.addEventListener("click", () => {
        heroAgentPrompt.value = chip.dataset.heroPrompt || "";
        heroAgentPrompt.focus();
      });
    });
    heroAgentForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const val = heroAgentPrompt.value.trim();
      try {
        if (val) sessionStorage.setItem("mms_pending_agent_prompt", val);
      } catch {}
      window.location.href = "/agent";
    });
  }

  // Landing page FAQ accordion + category filter tabs
  const faqItems = document.querySelectorAll(".faq-item");
  faqItems.forEach((item) => {
    const trigger = item.querySelector(".faq-trigger");
    if (!trigger) return;
    trigger.addEventListener("click", () => {
      const willOpen = !item.classList.contains("open");
      item.classList.toggle("open", willOpen);
      trigger.setAttribute("aria-expanded", willOpen ? "true" : "false");
    });
  });
  const faqTabs = document.querySelectorAll(".faq-tab[data-faq-filter]");
  faqTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      const filter = tab.dataset.faqFilter;
      faqTabs.forEach((t) => t.classList.toggle("active", t === tab));
      faqItems.forEach((item) => {
        const match = filter === "all" || item.dataset.faqCat === filter;
        item.classList.toggle("hidden", !match);
      });
    });
  });

  // Navbar user avatar dropdown menu & sign-out
  const userMenuBtn = document.getElementById("user-menu-btn");
  const userDropdown = document.getElementById("user-dropdown");
  const navLogoutBtn = document.getElementById("nav-logout-btn");
  if (userMenuBtn && userDropdown) {
    userMenuBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const open = userDropdown.classList.toggle("hidden");
      userMenuBtn.setAttribute("aria-expanded", open ? "false" : "true");
    });
    document.addEventListener("click", () => {
      userDropdown.classList.add("hidden");
      userMenuBtn.setAttribute("aria-expanded", "false");
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        userDropdown.classList.add("hidden");
        userMenuBtn.setAttribute("aria-expanded", "false");
      }
    });
  }
  if (navLogoutBtn) {
    navLogoutBtn.addEventListener("click", () => {
      fetch("/auth/logout", { method: "POST" }).then(() => { window.location.href = "/"; });
    });
  }

  if (initialState && initialState.dataset.shouldScroll === "1") {
    const scrollToStudio = () => {
      const studio = document.getElementById("studio");
      if (studio) studio.scrollIntoView({ behavior: "smooth", block: "start" });
    };
    if (document.readyState === "loading") window.addEventListener("DOMContentLoaded", scrollToStudio);
    else scrollToStudio();
  }
})();
