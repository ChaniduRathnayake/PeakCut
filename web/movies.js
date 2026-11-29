/* PeakCut Movie Studio UI (Split Movie into Parts, AI Highlights 9:16/16:9, AI Recap Narrator & Background Video) */
(function () {
  "use strict";

  const MV = {
    mode: "split",           // "split" | "highlights" | "recap"
    splitHow: "ranges",      // "ranges" | "every"
    ranges: "00:00 - 02:30 Opening scene\n02:30 - 05:00 Key turning point",
    everyMin: 3,
    fastCopy: false,
    partBadge: true,
    aspects: ["9:16"],
    targetSec: 60,
    voice: "en-US-GuyNeural",
    lang: "en",
    useSubs: true,
    snapCuts: false,
    captions: true,
    bg: "",
    bgRatio: 58,
    bgm: "",
    bgmVol: 16,
    file: null,
    url: "",
    busy: false,
    pct: 0,
    parsed: { ok: true, parts: [], error: "" },
    sampleAudio: null,
  };

  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function fmtDur(sec) {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
  }

  async function mvApi(path, opt) {
    const r = await fetch(path, opt);
    if (!r.ok) {
      let msg = r.statusText;
      try { msg = (await r.json()).detail || msg; } catch {}
      throw new Error(typeof msg === "string" ? msg : "Request failed");
    }
    return r.json();
  }

  const mvSend = (path, body, method = "POST") =>
    mvApi(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });

  function notify(msg, kind = "") {
    if (typeof window.toast === "function") window.toast(msg, kind);
  }

  let rangeTimer = 0;
  function checkRangesSoon() {
    clearTimeout(rangeTimer);
    rangeTimer = setTimeout(async () => {
      if (MV.mode !== "split" || MV.splitHow !== "ranges") return;
      try {
        MV.parsed = await mvSend("/api/movies/parse-ranges", { ranges: MV.ranges });
        renderRangePreview();
      } catch {}
    }, 200);
  }

  function renderRangePreview() {
    const box = document.getElementById("mv_range_prev");
    if (!box) return;
    if (!MV.ranges.trim()) {
      box.innerHTML = `<p class="sub">Write one timeframe per line, e.g. <code>00:01:30 - 00:03:45 Rooftop chase</code></p>`;
      return;
    }
    if (!MV.parsed.ok) {
      box.innerHTML = `<p class="sub" style="color:var(--bad);font-weight:600">${esc(MV.parsed.error)}</p>`;
      return;
    }
    const parts = MV.parsed.parts || [];
    box.innerHTML = `<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:6px">${parts.slice(0, 24).map(p =>
      `<span class="pill ok" style="font-weight:600">#${p.index} · ${fmtDur(p.start)}–${fmtDur(p.end)} (${fmtDur(p.duration)}) · ${esc(p.label)}</span>`
    ).join("")}${parts.length > 24 ? `<span class="pill">+${parts.length - 24} more</span>` : ""}</div>`;
  }

  async function uploadMovieChunked(file, options) {
    const start = await mvSend("/api/upload/start", {
      name: file.name,
      size: file.size,
      kind: "movie",
      options,
    });
    const { id, part, parts } = start;
    for (let n = 0; n < parts; n++) {
      const slice = file.slice(n * part, Math.min(file.size, (n + 1) * part));
      const r = await fetch(`/api/upload/${encodeURIComponent(id)}/${n}`, {
        method: "PUT",
        body: slice,
      });
      if (!r.ok) {
        let d = "Upload chunk failed";
        try { d = (await r.json()).detail || d; } catch {}
        throw new Error(d);
      }
      MV.pct = Math.round(((n + 1) / parts) * 100);
      const btn = document.getElementById("mv_go_btn");
      if (btn) btn.textContent = `Uploading movie… ${MV.pct}%`;
    }
    return mvSend(`/api/upload/${encodeURIComponent(id)}/finish`, {});
  }

  function buildOptions() {
    const opts = {
      mode: MV.mode,
      lang: MV.lang || "en",
      use_subs: !!MV.useSubs,
      captions: !!MV.captions,
      bg: MV.bg || "",
      bg_ratio: Number(MV.bgRatio) || 58,
      bgm: MV.bgm || "",
      bgm_vol: Number(MV.bgmVol) || 16,
      snap_cuts: !!MV.snapCuts,
    };
    if (MV.mode === "split") {
      opts.ranges = MV.splitHow === "ranges" ? MV.ranges.trim() : "";
      opts.every_min = Number(MV.everyMin) || 3;
      opts.fast_copy = !!MV.fastCopy;
      opts.part_badge = !!MV.partBadge;
      opts.aspects = MV.aspects.length ? MV.aspects : ["9:16"];
    } else {
      opts.aspects = MV.aspects.length ? MV.aspects : ["9:16"];
      opts.target_sec = Number(MV.targetSec) || (opts.aspects[0] === "16:9" ? 180 : 60);
      if (MV.mode === "recap") opts.voice = MV.voice || "en-US-GuyNeural";
    }
    return opts;
  }

  async function startMovieJob() {
    if (MV.busy) return;
    const urlVal = (document.getElementById("mv_url")?.value || MV.url || "").trim();
    MV.url = urlVal;
    if (!MV.file && !urlVal) {
      return notify("Drop/choose a movie file (.mp4, .mkv, .mov, .webm) or paste a video link first.", "bad");
    }
    if (MV.mode === "split" && MV.splitHow === "ranges" && !MV.ranges.trim()) {
      return notify("Enter at least one timeframe (e.g. 00:00 - 02:30 Opening), or switch to Every N minutes.", "bad");
    }
    MV.busy = true;
    MV.pct = 0;
    drawMovieStudio();
    try {
      const options = buildOptions();
      if (MV.file) {
        await uploadMovieChunked(MV.file, options);
      } else {
        await mvSend("/api/movies/url", { url: urlVal, options });
      }
      MV.file = null;
      MV.url = "";
      notify("Movie job queued! Watch live progress below.", "ok");
      if (typeof window.tick === "function") await window.tick();
    } catch (err) {
      notify(err.message || String(err), "bad");
    } finally {
      MV.busy = false;
      MV.pct = 0;
      drawMovieStudio();
    }
  }

  function drawMovieStudio() {
    const host = document.getElementById("mv_mount");
    if (!host) return;
    const st = window.S?.status || {};
    const bgs = st.backgrounds || [
      { id: "neon", name: "Neon Horizon Loop" },
      { id: "grid", name: "Cyber Pulse Loop" },
    ];
    const voices = st.voices?.voices || [
      { id: "en-US-GuyNeural", name: "Guy (US Male · Recap)" },
      { id: "en-US-ChristopherNeural", name: "Christopher (US Deep Male)" },
      { id: "en-US-JennyNeural", name: "Jenny (US Female)" },
      { id: "en-US-AriaNeural", name: "Aria (US Expressive Female)" },
      { id: "en-GB-RyanNeural", name: "Ryan (UK Male)" },
      { id: "en-GB-SoniaNeural", name: "Sonia (UK Female)" },
    ];
    const bgms = st.bgm_tracks || [];
    const wLangs = st.whisper?.langs || {};

    host.innerHTML = `
      <div class="card" style="margin-bottom:18px">
        <div class="row" style="justify-content:space-between;flex-wrap:wrap;gap:10px;margin-bottom:14px">
          <div>
            <h2 style="margin:0">Movie Clipper &amp; Recap Studio</h2>
            <p class="sub">Split full movies by exact scenes/intervals, cut AI story highlights (9:16 &amp; 16:9), or generate narrated movie recaps.</p>
          </div>
          <div class="seg" role="group" aria-label="Movie Studio mode">
            <button type="button" data-mv-mode="split" aria-pressed="${MV.mode === "split"}">Split into Parts</button>
            <button type="button" data-mv-mode="highlights" aria-pressed="${MV.mode === "highlights"}">AI Story Highlights</button>
            <button type="button" data-mv-mode="recap" aria-pressed="${MV.mode === "recap"}">AI Recap Narrator</button>
          </div>
        </div>

        <div class="ob wide" style="margin-bottom:12px">
          <div class="ot">1. Choose Movie File (.mkv, .mp4, .mov, .webm) or Video Link</div>
          <div class="row" style="gap:8px;flex-wrap:wrap">
            <button type="button" class="btn" id="mv_pick_file">${MV.file ? "✓ " + esc(MV.file.name) + " (" + (MV.file.size / 1048576).toFixed(1) + " MB)" : "Choose Movie File…"}</button>
            ${MV.file ? `<button type="button" class="btn sm ghost" id="mv_clear_file">Clear file</button>` : ""}
            <input id="mv_url" placeholder="Or paste a YouTube / video URL…" value="${esc(MV.url)}" style="flex:1;min-width:240px;height:38px;padding:0 12px;border-radius:10px;border:1px solid var(--line-2);background:#fff">
          </div>
        </div>

        ${MV.mode === "split" ? `
          <div class="ob wide" style="margin-bottom:12px">
            <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:8px">
              <div class="ot" style="margin:0">2. How to Split Scenes / Parts</div>
              <div class="seg" role="group">
                <button type="button" data-mv-how="ranges" aria-pressed="${MV.splitHow === "ranges"}">Exact Timeframes</button>
                <button type="button" data-mv-how="every" aria-pressed="${MV.splitHow === "every"}">Every N Minutes</button>
              </div>
            </div>
            ${MV.splitHow === "ranges" ? `
              <textarea id="mv_ranges" rows="4" style="width:100%;padding:10px 12px;border-radius:10px;border:1px solid var(--line-2);font-family:ui-monospace,Consolas,monospace;font-size:13px" placeholder="00:00 - 02:30 Opening scene&#10;02:30 - 05:15 Rooftop chase">${esc(MV.ranges)}</textarea>
              <div id="mv_range_prev"></div>
            ` : `
              <div class="row" style="gap:10px;align-items:center;flex-wrap:wrap">
                <label class="f" style="max-width:220px">Split every (minutes)
                  <input type="number" id="mv_every" min="0.5" max="60" step="0.5" value="${MV.everyMin}">
                </label>
                <span class="sub">Cuts cleanly on sentence pauses and camera cuts when Styled mode is active.</span>
              </div>
            `}
            <div class="row" style="gap:16px;margin-top:10px;flex-wrap:wrap">
              <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
                <input type="checkbox" id="mv_fast" ${MV.fastCopy ? "checked" : ""}>
                <span><b>Original widescreen frame cut</b> (skip 9:16 crop &amp; captions — frame-exact GPU cut)</span>
              </label>
              ${!MV.fastCopy ? `
                <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
                  <input type="checkbox" id="mv_badge" ${MV.partBadge ? "checked" : ""}>
                  <span>Show <b>"Part N/M"</b> corner badge</span>
                </label>` : ""}
            </div>
          </div>
        ` : `
          <div class="ob wide" style="margin-bottom:12px">
            <div class="ot">2. ${MV.mode === "recap" ? "AI Narrated Recap Settings" : "AI Story Highlights Settings"}</div>
            <div class="row" style="gap:14px;flex-wrap:wrap;align-items:flex-end">
              <label class="f" style="min-width:160px">Output Format
                <select id="mv_aspects">
                  <option value="9:16"${MV.aspects.join(",") === "9:16" ? " selected" : ""}>9:16 Vertical (Shorts / Reels)</option>
                  <option value="16:9"${MV.aspects.join(",") === "16:9" ? " selected" : ""}>16:9 Widescreen (YouTube)</option>
                  <option value="9:16,16:9"${MV.aspects.join(",") === "9:16,16:9" ? " selected" : ""}>Both 9:16 + 16:9</option>
                </select>
              </label>
              <label class="f" style="width:150px">Target Length (sec)
                <input type="number" id="mv_target" min="20" max="900" step="10" value="${MV.targetSec}">
              </label>
              ${MV.mode === "recap" ? `
                <label class="f" style="min-width:230px">Narrator Voice
                  <select id="mv_voice">${voices.map(v => `<option value="${esc(v.id)}"${v.id === MV.voice ? " selected" : ""}>${esc(v.name)}</option>`).join("")}</select>
                </label>
                <button type="button" class="btn sm" id="mv_voice_sample">▶ Hear Voice</button>
              ` : ""}
            </div>
          </div>
        `}

        ${!(MV.mode === "split" && MV.fastCopy) ? `
          <div class="og" style="margin-bottom:12px">
            <div class="ob">
              <div class="ot">Language &amp; Subtitles</div>
              <div class="row" style="gap:8px;flex-wrap:wrap;margin-bottom:8px">
                <select id="mv_lang" style="height:36px;padding:0 10px;border-radius:8px;border:1px solid var(--line-2);background:#fff;font-weight:600">
                  <option value="en"${MV.lang === "en" ? " selected" : ""}>English</option>
                  <option value="si"${MV.lang === "si" ? " selected" : ""}>Sinhala · සිංහල</option>
                  ${Object.entries(wLangs).filter(([k]) => k !== "si").map(([k, l]) => `<option value="${esc(k)}"${MV.lang === k ? " selected" : ""}>${esc(l)}</option>`).join("")}
                </select>
                <label style="display:flex;align-items:center;gap:6px;font-size:13px;cursor:pointer">
                  <input type="checkbox" id="mv_caps" ${MV.captions ? "checked" : ""}>Animated captions
                </label>
              </div>
              <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer;margin-bottom:4px">
                <input type="checkbox" id="mv_subs" ${MV.useSubs ? "checked" : ""}>Use embedded MKV/MP4 subtitles automatically when available (instant)
              </label>
              <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer">
                <input type="checkbox" id="mv_snap" ${MV.snapCuts ? "checked" : ""}>Snap auto-cuts to exact camera changes (prevents flash frames)
              </label>
            </div>

            <div class="ob">
              <div class="ot">Looping Bottom Background Video &amp; Music</div>
              <div class="row" style="gap:8px;flex-wrap:wrap;margin-bottom:8px">
                <select id="mv_bg" style="flex:1;min-width:170px;height:36px;padding:0 10px;border-radius:8px;border:1px solid var(--line-2);background:#fff;font-weight:600">
                  <option value="">No bottom loop (standard 9:16 / 16:9)</option>
                  ${bgs.map(b => `<option value="${esc(b.id)}"${MV.bg === b.id ? " selected" : ""}>${esc(b.name)}</option>`).join("")}
                </select>
                <button type="button" class="btn sm" id="mv_bg_up" title="Upload your own gameplay/satisfying MP4 loop">+ Upload Loop</button>
              </div>
              <div class="row" style="gap:8px;flex-wrap:wrap">
                <select id="mv_bgm" style="flex:1;min-width:160px;height:34px;padding:0 10px;border-radius:8px;border:1px solid var(--line-2);background:#fff">
                  <option value="">No background music</option>
                  ${bgms.map(t => `<option value="${esc(t.id)}"${MV.bgm === t.id ? " selected" : ""}>${esc(t.name)}</option>`).join("")}
                </select>
                ${MV.bg ? `<label style="font-size:12px;display:flex;align-items:center;gap:4px">Top movie % <input type="number" id="mv_bgratio" min="45" max="75" value="${MV.bgRatio}" style="width:56px;height:32px;padding:0 6px;border-radius:6px;border:1px solid var(--line-2)"></label>` : ""}
              </div>
            </div>
          </div>
        ` : ""}

        <div class="row" style="justify-content:flex-end;gap:10px">
          <button type="button" class="btn primary" id="mv_go_btn" ${MV.busy ? "disabled" : ""}>
            ${MV.busy ? (MV.pct ? `Uploading movie… ${MV.pct}%` : "Starting…") : MV.mode === "split" ? "Split Movie Now" : MV.mode === "recap" ? "Create AI Narrated Recap" : "Create AI Story Highlights"}
          </button>
        </div>
      </div>`;

    if (MV.mode === "split" && MV.splitHow === "ranges") {
      checkRangesSoon();
    }
    wireMovieDom(host);
  }

  function wireMovieDom(host) {
    host.querySelectorAll("[data-mv-mode]").forEach(b => {
      b.onclick = () => {
        MV.mode = b.dataset.mvMode;
        if (MV.mode !== "split") MV.snapCuts = true;
        else if (MV.splitHow === "ranges") MV.snapCuts = false;
        drawMovieStudio();
      };
    });
    host.querySelectorAll("[data-mv-how]").forEach(b => {
      b.onclick = () => {
        MV.splitHow = b.dataset.mvHow;
        MV.snapCuts = MV.splitHow === "every";
        drawMovieStudio();
      };
    });

    const pickBtn = document.getElementById("mv_pick_file");
    if (pickBtn) {
      pickBtn.onclick = () => {
        const inp = document.createElement("input");
        inp.type = "file";
        inp.accept = ".mp4,.mkv,.mov,.webm,video/*";
        inp.onchange = () => {
          if (inp.files?.[0]) {
            MV.file = inp.files[0];
            drawMovieStudio();
          }
        };
        inp.click();
      };
    }
    const clrBtn = document.getElementById("mv_clear_file");
    if (clrBtn) clrBtn.onclick = () => { MV.file = null; drawMovieStudio(); };

    const urlInp = document.getElementById("mv_url");
    if (urlInp) urlInp.oninput = () => { MV.url = urlInp.value; };

    const rng = document.getElementById("mv_ranges");
    if (rng) rng.oninput = () => { MV.ranges = rng.value; checkRangesSoon(); };

    const evInp = document.getElementById("mv_every");
    if (evInp) evInp.onchange = () => { MV.everyMin = Number(evInp.value) || 3; };

    const fastCk = document.getElementById("mv_fast");
    if (fastCk) fastCk.onchange = () => { MV.fastCopy = fastCk.checked; drawMovieStudio(); };

    const badgeCk = document.getElementById("mv_badge");
    if (badgeCk) badgeCk.onchange = () => { MV.partBadge = badgeCk.checked; };

    const aspSel = document.getElementById("mv_aspects");
    if (aspSel) {
      aspSel.onchange = () => {
        MV.aspects = aspSel.value.split(",");
        if (MV.aspects[0] === "16:9" && MV.targetSec === 60) MV.targetSec = 180;
        drawMovieStudio();
      };
    }
    const tgtInp = document.getElementById("mv_target");
    if (tgtInp) tgtInp.onchange = () => { MV.targetSec = Number(tgtInp.value) || 60; };

    const vSel = document.getElementById("mv_voice");
    if (vSel) vSel.onchange = () => { MV.voice = vSel.value; };

    const vSample = document.getElementById("mv_voice_sample");
    if (vSample) {
      vSample.onclick = () => {
        if (MV.sampleAudio) { try { MV.sampleAudio.pause(); } catch {} }
        vSample.textContent = "Loading…";
        const a = new Audio(`/api/voices/${encodeURIComponent(MV.voice)}/sample`);
        MV.sampleAudio = a;
        a.onplay = () => { vSample.textContent = "🔊 Playing…"; };
        a.onended = () => { vSample.textContent = "▶ Hear Voice"; };
        a.onerror = () => { vSample.textContent = "▶ Hear Voice"; notify("Could not play voice preview.", "bad"); };
        a.play().catch(() => { vSample.textContent = "▶ Hear Voice"; });
      };
    }

    const langSel = document.getElementById("mv_lang");
    if (langSel) langSel.onchange = () => { MV.lang = langSel.value; };
    const capsCk = document.getElementById("mv_caps");
    if (capsCk) capsCk.onchange = () => { MV.captions = capsCk.checked; };
    const subsCk = document.getElementById("mv_subs");
    if (subsCk) subsCk.onchange = () => { MV.useSubs = subsCk.checked; };
    const snapCk = document.getElementById("mv_snap");
    if (snapCk) snapCk.onchange = () => { MV.snapCuts = snapCk.checked; };

    const bgSel = document.getElementById("mv_bg");
    if (bgSel) bgSel.onchange = () => { MV.bg = bgSel.value; drawMovieStudio(); };
    const bgRatioInp = document.getElementById("mv_bgratio");
    if (bgRatioInp) bgRatioInp.onchange = () => { MV.bgRatio = Number(bgRatioInp.value) || 58; };
    const bgmSel = document.getElementById("mv_bgm");
    if (bgmSel) bgmSel.onchange = () => { MV.bgm = bgmSel.value; };

    const bgUpBtn = document.getElementById("mv_bg_up");
    if (bgUpBtn) {
      bgUpBtn.onclick = () => {
        const inp = document.createElement("input");
        inp.type = "file";
        inp.accept = ".mp4,.mov,.webm,.mkv";
        inp.onchange = async () => {
          const f = inp.files?.[0];
          if (!f) return;
          bgUpBtn.disabled = true;
          bgUpBtn.textContent = "Uploading…";
          try {
            const fd = new FormData();
            fd.append("file", f);
            const res = await mvApi("/api/backgrounds/upload", { method: "POST", body: fd });
            if (window.S?.status) window.S.status.backgrounds = res.backgrounds;
            MV.bg = res.id;
            notify(`Added background loop "${res.name}"`, "ok");
          } catch (err) {
            notify(err.message, "bad");
          } finally {
            drawMovieStudio();
          }
        };
        inp.click();
      };
    }

    const goBtn = document.getElementById("mv_go_btn");
    if (goBtn) goBtn.onclick = startMovieJob;
  }

  window.PeakCutMovies = {
    mount: () => drawMovieStudio(),
    state: MV,
  };
})();
