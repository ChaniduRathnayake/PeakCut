/* ============================================================
   OpenCut Multi-Track Timeline Editor for PeakCut (web/editor.js)
   Zero-build vanilla JS:
   - 9 OpenCut Asset Tabs: Media, Sounds, Text, Stickers, Effects, Transitions, Captions, Adjustment, Settings
   - Interactive 60fps HTML5 <canvas> preview with drag-to-move, keyframes, LUTs, masks, and animated captions
   - Multi-Track Waveform Timeline with Split (S), Trim, Markers (M), Duplicate (D), Copy/Paste, Snap, Undo/Redo
   - GPU FFmpeg Export + Save to Library for social scheduling & auto-posting
   ============================================================ */
(function () {
  "use strict";

  const OC = {
    mounted: false,
    projects: [],
    proj: null,
    media: { uploads: [], clips: [], bgm: [], sfx: [], backgrounds: [], stickers: [], fonts: [], luts: [], transitions: [], effects: [] },
    tab: "media",
    selIds: new Set(),
    clipboard: null,
    undoStack: [],
    redoStack: [],
    playing: false,
    time: 0,
    pxPerSec: 65,
    snap: true,
    saveTimer: 0,
    exporting: false,
    rafId: 0,
    lastFrameTs: 0,
    videoEls: new Map(),
    audioEls: new Map(),
    imageEls: new Map(),
    waveCache: new Map(),
  };

  const TABS = [
    ["media", "Media", "film"],
    ["sounds", "Sounds", "radio"],
    ["text", "Text", "chat"],
    ["stickers", "Stickers", "bulb"],
    ["effects", "Effects", "bolt"],
    ["transitions", "Trans.", "scissors"],
    ["captions", "Captions", "receipt"],
    ["adjustment", "Adjust", "sliders"],
    ["settings", "Canvas", "cog"],
  ];

  const ASPECTS = ["9:16", "16:9", "1:1", "4:5"];
  const CANVAS_DIMS = { "9:16": [1080, 1920], "16:9": [1920, 1080], "1:1": [1080, 1080], "4:5": [1080, 1350] };

  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const uid = p => p + "-" + Math.random().toString(36).slice(2, 9);
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const fmtTc = sec => {
    sec = Math.max(0, Number(sec) || 0);
    const m = Math.floor(sec / 60), s = Math.floor(sec % 60), ms = Math.floor((sec % 1) * 10);
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}.${ms}`;
  };

  function iconSvg(name) {
    if (typeof window.ic === "function") return window.ic(name);
    return "";
  }

  function notify(msg, kind) {
    if (typeof window.toast === "function") window.toast(msg, kind || "");
  }

  async function ocApi(path, opt) {
    const r = await fetch(path, opt);
    if (!r.ok) {
      let msg = r.statusText;
      try { msg = (await r.json()).detail || msg; } catch {}
      throw new Error(typeof msg === "string" ? msg : "Editor request failed");
    }
    return r.json();
  }

  const ocSend = (path, body, method = "POST") =>
    ocApi(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });

  function projDuration() {
    if (!OC.proj || !Array.isArray(OC.proj.items) || !OC.proj.items.length) return 10;
    return Math.max(2, ...OC.proj.items.map(it => (Number(it.start) || 0) + (Number(it.duration) || 0)));
  }

  function primarySelected() {
    if (!OC.proj || !OC.selIds.size) return null;
    const first = [...OC.selIds][0];
    return (OC.proj.items || []).find(it => it.id === first) || null;
  }

  function pushUndo() {
    if (!OC.proj) return;
    OC.undoStack.push(JSON.stringify({
      canvas: OC.proj.canvas,
      tracks: OC.proj.tracks,
      items: OC.proj.items,
      bookmarks: OC.proj.bookmarks,
      adjustments: OC.proj.adjustments,
    }));
    if (OC.undoStack.length > 50) OC.undoStack.shift();
    OC.redoStack.length = 0;
  }

  function undo() {
    if (!OC.proj || !OC.undoStack.length) return;
    OC.redoStack.push(JSON.stringify({
      canvas: OC.proj.canvas,
      tracks: OC.proj.tracks,
      items: OC.proj.items,
      bookmarks: OC.proj.bookmarks,
      adjustments: OC.proj.adjustments,
    }));
    Object.assign(OC.proj, JSON.parse(OC.undoStack.pop()));
    scheduleSave();
    renderAll();
  }

  function redo() {
    if (!OC.proj || !OC.redoStack.length) return;
    OC.undoStack.push(JSON.stringify({
      canvas: OC.proj.canvas,
      tracks: OC.proj.tracks,
      items: OC.proj.items,
      bookmarks: OC.proj.bookmarks,
      adjustments: OC.proj.adjustments,
    }));
    Object.assign(OC.proj, JSON.parse(OC.redoStack.pop()));
    scheduleSave();
    renderAll();
  }

  function scheduleSave() {
    if (!OC.proj) return;
    clearTimeout(OC.saveTimer);
    const ind = document.getElementById("oc_save_state");
    if (ind) ind.textContent = "Saving…";
    OC.saveTimer = setTimeout(async () => {
      if (!OC.proj) return;
      try {
        const saved = await ocSend(`/api/editor/projects/${encodeURIComponent(OC.proj.id)}`, OC.proj, "PUT");
        OC.proj.updated_at = saved.updated_at;
        const ind2 = document.getElementById("oc_save_state");
        if (ind2) ind2.textContent = "Saved";
      } catch (e) {
        const ind2 = document.getElementById("oc_save_state");
        if (ind2) ind2.textContent = "Unsaved";
      }
    }, 550);
  }

  /* ============================================================ Media Element Cache & Playback */
  function mediaUrlFor(it) {
    if (it.src_url) return it.src_url;
    const mid = String(it.media_id || "");
    if (!mid) return "";
    if (mid.startsWith("m-")) return `/api/editor/media/${encodeURIComponent(mid)}/file`;
    if (mid.startsWith("clip:")) {
      const found = (OC.media.clips || []).find(c => c.id === mid);
      return found ? found.url : "";
    }
    if (mid.startsWith("bgm:")) return `/api/editor/sound/bgm/${encodeURIComponent(mid.slice(4))}`;
    if (mid.startsWith("sfx:")) return `/api/editor/sound/sfx/${encodeURIComponent(mid.slice(4))}`;
    if (mid.startsWith("bg:")) return `/api/editor/background/${encodeURIComponent(mid.slice(3))}`;
    return "";
  }

  function getVideoEl(it) {
    const url = mediaUrlFor(it);
    if (!url) return null;
    const key = it.id + "|" + url;
    let v = OC.videoEls.get(key);
    if (!v) {
      v = document.createElement("video");
      v.src = url;
      v.preload = "auto";
      v.playsInline = true;
      v.crossOrigin = "anonymous";
      OC.videoEls.set(key, v);
    }
    return v;
  }

  function getAudioEl(it) {
    const url = mediaUrlFor(it);
    if (!url) return null;
    const key = it.id + "|" + url;
    let a = OC.audioEls.get(key);
    if (!a) {
      a = new Audio(url);
      a.preload = "auto";
      a.loop = String(it.media_id || "").startsWith("bgm:");
      OC.audioEls.set(key, a);
    }
    return a;
  }

  function getImageEl(it) {
    const url = mediaUrlFor(it);
    if (!url) return null;
    let im = OC.imageEls.get(url);
    if (!im) {
      im = new Image();
      im.src = url;
      im.onload = () => drawCanvas();
      OC.imageEls.set(url, im);
    }
    return im;
  }

  function pauseAllMedia() {
    for (const v of OC.videoEls.values()) { try { v.pause(); } catch {} }
    for (const a of OC.audioEls.values()) { try { a.pause(); } catch {} }
  }

  function setPlay(on) {
    OC.playing = !!on;
    const btn = document.getElementById("oc_play_btn");
    if (btn) btn.innerHTML = iconSvg(OC.playing ? "pause" : "play");
    if (!OC.playing) {
      pauseAllMedia();
      cancelAnimationFrame(OC.rafId);
      drawCanvas();
    } else {
      if (OC.time >= projDuration() - 0.05) OC.time = 0;
      OC.lastFrameTs = performance.now();
      OC.rafId = requestAnimationFrame(tickPlayback);
    }
  }

  function seekTo(sec) {
    OC.time = clamp(sec, 0, Math.max(2, projDuration()));
    syncMediaToTime(true);
    updatePlayheadDom();
    drawCanvas();
  }

  function syncMediaToTime(forceSeek) {
    if (!OC.proj) return;
    const tracksById = Object.fromEntries((OC.proj.tracks || []).map(t => [t.id, t]));
    for (const it of OC.proj.items || []) {
      const tr = tracksById[it.track] || {};
      const st = Number(it.start) || 0;
      const dur = Number(it.duration) || 3;
      const active = OC.time >= st && OC.time < st + dur;
      const speed = clamp(Number(it.speed) || 1, 0.25, 4);
      const targetTime = (Number(it.in_point) || 0) + (OC.time - st) * speed;

      if (it.kind === "video") {
        const v = getVideoEl(it);
        if (!v) continue;
        v.muted = !!(it.muted || tr.muted);
        v.volume = clamp(Number(it.volume ?? 1), 0, 1);
        v.playbackRate = speed;
        if (active && !tr.hidden) {
          if (forceSeek || Math.abs((v.currentTime || 0) - targetTime) > 0.28) {
            try { v.currentTime = targetTime; } catch {}
          }
          if (OC.playing && v.paused) v.play().catch(() => {});
          else if (!OC.playing && !v.paused) v.pause();
        } else if (!v.paused) {
          v.pause();
        }
      } else if (it.kind === "audio") {
        const a = getAudioEl(it);
        if (!a) continue;
        a.muted = !!(it.muted || tr.muted);
        a.volume = clamp(Number(it.volume ?? 1), 0, 1);
        a.playbackRate = speed;
        if (active && !a.muted) {
          const modT = a.loop && a.duration ? (targetTime % a.duration) : targetTime;
          if (forceSeek || Math.abs((a.currentTime || 0) - modT) > 0.3) {
            try { a.currentTime = modT; } catch {}
          }
          if (OC.playing && a.paused) a.play().catch(() => {});
          else if (!OC.playing && !a.paused) a.pause();
        } else if (!a.paused) {
          a.pause();
        }
      }
    }
  }

  function tickPlayback(now) {
    if (!OC.playing || !OC.mounted) return;
    const dt = Math.min(0.1, (now - OC.lastFrameTs) / 1000);
    OC.lastFrameTs = now;
    const total = projDuration();
    OC.time += dt;
    if (OC.time >= total) {
      OC.time = total;
      setPlay(false);
      updatePlayheadDom();
      return;
    }
    syncMediaToTime(false);
    updatePlayheadDom();
    drawCanvas();
    OC.rafId = requestAnimationFrame(tickPlayback);
  }

  /* ============================================================ Keyframe Interpolation & Canvas Compositor */
  function easeVal(p, mode) {
    p = clamp(p, 0, 1);
    if (mode === "ease_in") return p * p;
    if (mode === "ease_out") return 1 - (1 - p) * (1 - p);
    if (mode === "ease_in_out") return p < 0.5 ? 2 * p * p : 1 - 2 * (1 - p) * (1 - p);
    return p;
  }

  function evalItemProp(it, prop, fallback) {
    const kfs = it.keyframes;
    const base = Number(it[prop] ?? fallback);
    if (!Array.isArray(kfs) || !kfs.length) return base;
    const relT = OC.time - (Number(it.start) || 0);
    if (relT <= kfs[0].t) return Number(kfs[0][prop] ?? base);
    if (relT >= kfs[kfs.length - 1].t) return Number(kfs[kfs.length - 1][prop] ?? base);
    for (let i = 0; i < kfs.length - 1; i++) {
      const a = kfs[i], b = kfs[i + 1];
      if (relT >= a.t && relT <= b.t) {
        const p = easeVal((relT - a.t) / Math.max(0.01, b.t - a.t), b.easing || "linear");
        const va = Number(a[prop] ?? base), vb = Number(b[prop] ?? base);
        return va + (vb - va) * p;
      }
    }
    return base;
  }

  function cssFilterFor(adj, effect, intensity) {
    const parts = [];
    const a = adj || {};
    const lut = a.lut || "none";
    let br = 1 + (Number(a.brightness) || 0);
    let co = Number(a.contrast ?? 1);
    let sa = Number(a.saturation ?? 1);
    if (lut === "warm_cinema") { br *= 1.02; co *= 1.1; sa *= 1.14; parts.push("sepia(12%)"); }
    else if (lut === "cool_teal") { co *= 1.12; sa *= 1.06; parts.push("hue-rotate(-8deg)"); }
    else if (lut === "vintage_film") { br *= 1.03; co *= 0.94; sa *= 0.82; parts.push("sepia(22%)"); }
    else if (lut === "high_punch") { co *= 1.22; sa *= 1.25; }
    else if (lut === "noir_bw") { co *= 1.28; sa = 0; }

    if (Math.abs(br - 1) > 0.01) parts.push(`brightness(${br.toFixed(2)})`);
    if (Math.abs(co - 1) > 0.01) parts.push(`contrast(${co.toFixed(2)})`);
    if (Math.abs(sa - 1) > 0.01) parts.push(`saturate(${sa.toFixed(2)})`);
    if ((Number(a.blur) || 0) > 0.2) parts.push(`blur(${(Number(a.blur) * 0.4).toFixed(1)}px)`);

    const k = clamp(Number(intensity ?? 0.5), 0.1, 1);
    if (effect === "blur") parts.push(`blur(${(6 * k).toFixed(1)}px)`);
    else if (effect === "sepia") parts.push("sepia(85%)");
    else if (effect === "grayscale") parts.push("grayscale(100%)");
    else if (effect === "glow") parts.push(`brightness(${(1 + 0.1 * k).toFixed(2)}) contrast(${(1 + 0.15 * k).toFixed(2)})`);
    return parts.length ? parts.join(" ") : "none";
  }

  function drawCanvas() {
    const cvs = document.getElementById("oc_canvas");
    if (!cvs || !OC.proj) return;
    const ctx2d = cvs.getContext("2d");
    const aspect = OC.proj.canvas?.aspect || "9:16";
    const [cw, ch] = CANVAS_DIMS[aspect] || [1080, 1920];
    // Render preview at 0.5x internal resolution for crisp 60fps performance
    const pw = Math.round(cw * 0.5), ph = Math.round(ch * 0.5);
    if (cvs.width !== pw || cvs.height !== ph) {
      cvs.width = pw;
      cvs.height = ph;
    }

    // Fit CSS display box cleanly into stage wrapper
    const wrap = cvs.closest(".oc-canvas-box") || cvs.closest(".oc-stage-wrap");
    if (wrap) {
      const maxW = Math.max(140, wrap.clientWidth - 8);
      const maxH = Math.max(140, wrap.clientHeight - 8);
      const ratio = Math.min(maxW / pw, maxH / ph);
      cvs.style.width = Math.round(pw * ratio) + "px";
      cvs.style.height = Math.round(ph * ratio) + "px";
    }

    ctx2d.save();
    ctx2d.fillStyle = OC.proj.canvas?.bg_color || "#0E0B09";
    ctx2d.fillRect(0, 0, pw, ph);

    const tracksById = Object.fromEntries((OC.proj.tracks || []).map((t, idx) => [t.id, { ...t, order: idx }]));
    const active = (OC.proj.items || []).filter(it => {
      const tr = tracksById[it.track];
      if (tr?.hidden) return false;
      const st = Number(it.start) || 0, dur = Number(it.duration) || 3;
      return OC.time >= st && OC.time <= st + dur;
    });

    const priority = { video: 0, image: 0, sticker: 1, text: 2, caption: 3 };
    active.sort((a, b) => (priority[a.kind] ?? 1) - (priority[b.kind] ?? 1) || ((tracksById[a.track]?.order ?? 0) - (tracksById[b.track]?.order ?? 0)));

    const globalFilter = cssFilterFor(OC.proj.adjustments, "none", 0);

    for (const it of active) {
      if (it.kind === "audio") continue;
      const cx = (evalItemProp(it, "x", 50) / 100) * pw;
      const cy = (evalItemProp(it, "y", 50) / 100) * ph;
      const sc = evalItemProp(it, "scale", 1);
      const rot = (evalItemProp(it, "rotation", 0) * Math.PI) / 180;
      let op = clamp(evalItemProp(it, "opacity", 1), 0, 1);

      const relT = OC.time - (Number(it.start) || 0);
      const trDur = Math.min((Number(it.duration) || 3) * 0.45, Number(it.transition_dur) || 0.35);
      let slideX = 0, slideY = 0;
      if (it.transition_in && it.transition_in !== "none" && relT < trDur) {
        const p = clamp(relT / Math.max(0.05, trDur), 0, 1);
        if (["fade", "dissolve", "fadeblack", "fadewhite"].includes(it.transition_in)) op *= p;
        else if (it.transition_in === "wipeleft") slideX = (1 - p) * pw;
        else if (it.transition_in === "wiperight") slideX = -(1 - p) * pw;
        else if (it.transition_in === "slideup") slideY = (1 - p) * ph;
        else if (it.transition_in === "slidedown") slideY = -(1 - p) * ph;
      }

      ctx2d.save();
      ctx2d.globalAlpha = op;
      const itemFilter = cssFilterFor(it.adjustments, it.effect, it.effect_intensity);
      ctx2d.filter = [globalFilter !== "none" ? globalFilter : "", itemFilter !== "none" ? itemFilter : ""].filter(Boolean).join(" ") || "none";
      ctx2d.translate(cx + slideX, cy + slideY);
      if (rot) ctx2d.rotate(rot);
      ctx2d.scale((it.flip_h ? -1 : 1) * sc, (it.flip_v ? -1 : 1) * sc);

      if (it.kind === "video" || it.kind === "image") {
        const srcEl = it.kind === "video" ? getVideoEl(it) : getImageEl(it);
        const sw = it.kind === "video" ? (srcEl?.videoWidth || 0) : (srcEl?.naturalWidth || 0);
        const sh = it.kind === "video" ? (srcEl?.videoHeight || 0) : (srcEl?.naturalHeight || 0);
        if (srcEl && sw > 0 && sh > 0) {
          if (it.slot === "top" || it.slot === "bottom") {
            ctx2d.setTransform(1, 0, 0, 1, 0, 0);
            const halfH = Math.floor(ph / 2);
            const boxY = it.slot === "top" ? 0 : halfH;
            const boxH = it.slot === "top" ? halfH : (ph - halfH);
            ctx2d.beginPath();
            ctx2d.rect(0, boxY, pw, boxH);
            ctx2d.clip();
            const cov = Math.max(pw / sw, boxH / sh) * Math.max(0.2, sc);
            const dw = sw * cov, dh = sh * cov;
            ctx2d.drawImage(srcEl, (pw - dw) / 2 + slideX, boxY + (boxH - dh) / 2 + slideY, dw, dh);
          } else {
            const fit = Math.min(pw / sw, ph / sh);
            const dw = sw * fit, dh = sh * fit;
            if (it.mask && it.mask.shape && it.mask.shape !== "none") {
              const mx = -dw / 2 + (dw * (it.mask.x || 0)) / 100;
              const my = -dh / 2 + (dh * (it.mask.y || 0)) / 100;
              const mw = (dw * (it.mask.w || 100)) / 100;
              const mh = (dh * (it.mask.h || 100)) / 100;
              ctx2d.beginPath();
              if (it.mask.shape === "circle") {
                ctx2d.ellipse(mx + mw / 2, my + mh / 2, mw / 2, mh / 2, 0, 0, Math.PI * 2);
              } else {
                ctx2d.rect(mx, my, mw, mh);
              }
              ctx2d.clip();
            }
            ctx2d.drawImage(srcEl, -dw / 2, -dh / 2, dw, dh);
          }
        }
      } else if (it.kind === "text" || it.kind === "sticker") {
        const stObj = it.kind === "sticker" ? (OC.media.stickers || []).find(s => s.id === it.sticker_id) : null;
        const txt = stObj ? stObj.glyph : (it.text || "Text");
        const fsize = Math.round(((Number(it.font_size) || 72) * 0.5));
        ctx2d.font = `800 ${fsize}px "${it.font || "Poppins"}", sans-serif`;
        ctx2d.textAlign = "center";
        ctx2d.textBaseline = "middle";
        const metrics = ctx2d.measureText(txt);
        const bw = metrics.width + 28, bh = fsize * 1.45;
        if (it.bg_box || (stObj && stObj.kind === "badge")) {
          ctx2d.fillStyle = stObj?.color || it.bg_color || "#14100E";
          ctx2d.beginPath();
          ctx2d.roundRect(-bw / 2, -bh / 2, bw, bh, Math.min(12, bh / 2));
          ctx2d.fill();
        } else if ((Number(it.outline) || 0) > 0) {
          ctx2d.lineWidth = Math.max(2, (Number(it.outline) || 4) * 0.6);
          ctx2d.strokeStyle = "#000000";
          ctx2d.strokeText(txt, 0, 0);
        }
        ctx2d.fillStyle = stObj ? "#FFFFFF" : (it.color || "#FFFFFF");
        ctx2d.fillText(txt, 0, 0);
      } else if (it.kind === "caption" && Array.isArray(it.words) && it.words.length) {
        // Draw active 3-word group around OC.time
        const idx = it.words.findIndex(w => OC.time >= w.s - 0.05 && OC.time <= w.e + 0.2);
        if (idx >= 0) {
          const grpStart = Math.floor(idx / 3) * 3;
          const grp = it.words.slice(grpStart, grpStart + 3);
          const fsize = Math.round(((Number(it.font_size) || 84) * 0.42));
          ctx2d.font = `800 ${fsize}px "${it.font || "Poppins"}", sans-serif`;
          ctx2d.textBaseline = "middle";
          const gap = fsize * 0.3;
          const widths = grp.map(w => ctx2d.measureText(w.w.toUpperCase()).width);
          const totalW = widths.reduce((a, b) => a + b, 0) + gap * Math.max(0, grp.length - 1);
          let curX = -totalW / 2;
          grp.forEach((w, gi) => {
            const activeW = (grpStart + gi) === idx;
            const txt = w.w.toUpperCase();
            ctx2d.lineWidth = 4;
            ctx2d.strokeStyle = "#000";
            ctx2d.strokeText(txt, curX, 0);
            ctx2d.fillStyle = activeW || w.hl ? (it.hi_color || "#FFF000") : (it.color || "#FFFFFF");
            ctx2d.fillText(txt, curX, 0);
            curX += widths[gi] + gap;
          });
        }
      }

      // Draw selection frame if selected
      if (OC.selIds.has(it.id)) {
        ctx2d.filter = "none";
        ctx2d.strokeStyle = "#FF8B33";
        ctx2d.lineWidth = 2 / Math.max(0.2, sc);
        ctx2d.strokeRect(-pw * 0.22, -ph * 0.08, pw * 0.44, ph * 0.16);
      }
      ctx2d.restore();
    }
    ctx2d.restore();
  }

  /* ============================================================ Timeline Editing Operations */
  function addItemToTrack(spec) {
    if (!OC.proj) return;
    pushUndo();
    const trId = spec.track || "V1";
    // Place at playhead if track is clear there, else append at end of track
    const existing = (OC.proj.items || []).filter(x => x.track === trId);
    let startAt = Math.round(OC.time * 100) / 100;
    const dur = Number(spec.duration) || 4;
    const overlaps = existing.some(x => startAt < x.start + x.duration - 0.02 && startAt + dur > x.start + 0.02);
    if (overlaps) {
      startAt = existing.length ? Math.max(...existing.map(x => x.start + x.duration)) : 0;
    }
    const item = {
      id: uid("it"),
      kind: spec.kind || "video",
      track: trId,
      name: spec.name || "Clip",
      media_id: spec.media_id || "",
      src_url: spec.src_url || "",
      start: Math.round(startAt * 100) / 100,
      duration: Math.round(dur * 100) / 100,
      in_point: Number(spec.in_point) || 0,
      speed: 1,
      volume: spec.volume ?? 1,
      muted: false,
      fade_in: spec.fade_in || 0,
      fade_out: spec.fade_out || 0,
      x: spec.x ?? 50,
      y: spec.y ?? 50,
      scale: spec.scale ?? 1,
      slot: spec.slot || "full",
      rotation: 0,
      opacity: 1,
      flip_h: false,
      flip_v: false,
      transition_in: "none",
      transition_dur: 0.35,
      effect: "none",
      effect_intensity: 0.5,
      adjustments: { lut: "none", brightness: 0, contrast: 1, saturation: 1, gamma: 1, temperature: 0, vignette: 0, sharpen: 0, blur: 0, grain: 0 },
      mask: { shape: "none", x: 0, y: 0, w: 100, h: 100, radius: 0, feather: 0, invert: false },
      keyframes: [],
      text: spec.text || "",
      font: spec.font || "Poppins ExtraBold",
      font_size: spec.font_size || 72,
      color: spec.color || "#FFFFFF",
      hi_color: spec.hi_color || "#FFF000",
      bg_color: spec.bg_color || "#14100E",
      bg_box: spec.bg_box ?? (spec.kind === "text"),
      outline: spec.outline ?? 6,
      align: "center",
      sticker_id: spec.sticker_id || "fire",
      words: spec.words || [],
    };
    OC.proj.items.push(item);
    OC.selIds = new Set([item.id]);
    scheduleSave();
    renderAll();
    syncMediaToTime(true);
  }

  function splitAtPlayhead() {
    if (!OC.proj) return;
    const t = OC.time;
    const targets = (OC.proj.items || []).filter(it =>
      (OC.selIds.size ? OC.selIds.has(it.id) : true) && t > it.start + 0.15 && t < it.start + it.duration - 0.15
    );
    if (!targets.length) return notify("Move the playhead inside a clip to split it.");
    pushUndo();
    const newSel = new Set();
    for (const it of targets) {
      const leftDur = Math.round((t - it.start) * 100) / 100;
      const rightDur = Math.round((it.duration - leftDur) * 100) / 100;
      const speed = Number(it.speed) || 1;
      const right = JSON.parse(JSON.stringify(it));
      right.id = uid("it");
      right.start = Math.round(t * 100) / 100;
      right.duration = rightDur;
      right.in_point = Math.round(((Number(it.in_point) || 0) + leftDur * speed) * 100) / 100;
      it.duration = leftDur;
      OC.proj.items.push(right);
      newSel.add(right.id);
    }
    OC.selIds = newSel;
    scheduleSave();
    renderAll();
  }

  function deleteSelected() {
    if (!OC.proj || !OC.selIds.size) return;
    pushUndo();
    OC.proj.items = (OC.proj.items || []).filter(it => !OC.selIds.has(it.id));
    OC.selIds.clear();
    scheduleSave();
    renderAll();
  }

  function duplicateSelected() {
    const sel = primarySelected();
    if (!sel || !OC.proj) return;
    pushUndo();
    const copy = JSON.parse(JSON.stringify(sel));
    copy.id = uid("it");
    copy.start = Math.round((sel.start + sel.duration) * 100) / 100;
    OC.proj.items.push(copy);
    OC.selIds = new Set([copy.id]);
    scheduleSave();
    renderAll();
  }

  function detachAudioFromSelected() {
    const sel = primarySelected();
    if (!sel || sel.kind !== "video" || !sel.media_id) return notify("Select a video clip first.");
    pushUndo();
    sel.muted = true;
    const aud = {
      id: uid("it"),
      kind: "audio",
      track: "A1",
      name: sel.name + " (Audio)",
      media_id: sel.media_id,
      src_url: sel.src_url || "",
      start: sel.start,
      duration: sel.duration,
      in_point: sel.in_point || 0,
      speed: sel.speed || 1,
      volume: sel.volume ?? 1,
      muted: false,
      fade_in: 0,
      fade_out: 0,
    };
    OC.proj.items.push(aud);
    OC.selIds = new Set([aud.id]);
    scheduleSave();
    renderAll();
    notify("Audio separated onto Main Audio track", "ok");
  }

  function toggleBookmark() {
    if (!OC.proj) return;
    pushUndo();
    OC.proj.bookmarks = OC.proj.bookmarks || [];
    const nearIdx = OC.proj.bookmarks.findIndex(b => Math.abs(b.t - OC.time) < 0.25);
    if (nearIdx >= 0) {
      OC.proj.bookmarks.splice(nearIdx, 1);
      notify("Marker removed");
    } else {
      OC.proj.bookmarks.push({ t: Math.round(OC.time * 100) / 100, label: `Marker ${OC.proj.bookmarks.length + 1}` });
      OC.proj.bookmarks.sort((a, b) => a.t - b.t);
      notify("Marker added", "ok");
    }
    scheduleSave();
    renderTimeline();
  }

  function addKeyframeAtPlayhead() {
    const sel = primarySelected();
    if (!sel) return;
    pushUndo();
    sel.keyframes = sel.keyframes || [];
    const relT = clamp(Math.round((OC.time - sel.start) * 100) / 100, 0, sel.duration);
    const existing = sel.keyframes.find(k => Math.abs(k.t - relT) < 0.08);
    const snapKf = {
      t: relT,
      x: Math.round(evalItemProp(sel, "x", 50) * 10) / 10,
      y: Math.round(evalItemProp(sel, "y", 50) * 10) / 10,
      scale: Math.round(evalItemProp(sel, "scale", 1) * 100) / 100,
      rotation: Math.round(evalItemProp(sel, "rotation", 0) * 10) / 10,
      opacity: Math.round(evalItemProp(sel, "opacity", 1) * 100) / 100,
      easing: existing?.easing || "ease_in_out",
    };
    if (existing) Object.assign(existing, snapKf);
    else sel.keyframes.push(snapKf);
    sel.keyframes.sort((a, b) => a.t - b.t);
    scheduleSave();
    renderInspector();
    notify(`Keyframe set at +${relT.toFixed(2)}s`, "ok");
  }

  /* ============================================================ UI Rendering */
  function renderDrawer() {
    const box = document.getElementById("oc_drawer");
    if (!box || !OC.proj) return;
    const t = OC.tab;

    if (t === "media") {
      const ups = OC.media.uploads || [];
      const clips = OC.media.clips || [];
      const bgs = OC.media.backgrounds || [];
      box.innerHTML = `
        <div class="oc-insp-sec" style="background:var(--frame);padding:10px;border:1px solid var(--brand);border-radius:9px">
          <h4 style="margin:0;color:var(--brand)"><span>⬒ Top + Bottom Video Template</span></h4>
          <p class="oc-drawer-sub" style="margin:2px 0 6px">Place one video on the top half (Track V1) and a second video on the bottom half (Track V2).</p>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px">
            <button type="button" class="oc-btn primary" data-oc="uploadslot" data-slot="top" title="Upload & place video on top half">⬆ Top Video</button>
            <button type="button" class="oc-btn primary" data-oc="uploadslot" data-slot="bottom" title="Upload & place 2nd video on bottom half">⬇ Bottom Video</button>
          </div>
          <button type="button" class="oc-btn" style="width:100%;margin-top:6px" data-oc="applysplit">⇄ Stack Existing V1 + V2 Clips (Top / Bottom)</button>
        </div>
        <h3><span>Project Media</span><button type="button" class="oc-btn primary" data-oc="upload">${iconSvg("up")}Upload</button></h3>
        <p class="oc-drawer-sub">Upload video, audio, or images, or drop any finished PeakCut clip onto the timeline.</p>
        ${ups.length ? `<div class="oc-asset-grid">${ups.map(m => `
          <button type="button" class="oc-asset" data-oc="addmedia" data-mid="${esc(m.id)}" data-kind="${esc(m.kind)}" data-name="${esc(m.name)}" data-dur="${m.duration}" data-url="${esc(m.url)}">
            <div class="oc-asset-th">${m.thumb ? `<img src="${esc(m.thumb)}" alt="">` : m.kind === "audio" ? "🎵" : "🎬"}<span class="oc-asset-dur">${m.duration}s</span></div>
            <span class="oc-asset-title">${esc(m.name)}</span><span class="oc-asset-add">+</span>
          </button>`).join("")}</div>` : ""}
        <h3><span>Your PeakCut Clips (${clips.length})</span></h3>
        ${clips.length ? `<div class="oc-asset-grid">${clips.slice(0, 24).map(c => `
          <button type="button" class="oc-asset" data-oc="addmedia" data-mid="${esc(c.id)}" data-kind="video" data-name="${esc(c.name)}" data-dur="${c.duration}" data-url="${esc(c.url)}">
            <div class="oc-asset-th">${c.thumb ? `<img src="${esc(c.thumb)}" alt="">` : "🎬"}<span class="oc-asset-dur">${c.duration}s</span></div>
            <span class="oc-asset-title">${esc(c.name)}</span><span class="oc-asset-add">+</span>
          </button>`).join("")}</div>` : `<p class="oc-drawer-sub">No finished clips yet. Upload a video above or clip one from Home.</p>`}
        ${bgs.length ? `<h3><span>Motion Backgrounds</span></h3><div class="oc-asset-grid">${bgs.map(b => `
          <button type="button" class="oc-asset" data-oc="addmedia" data-mid="${esc(b.id)}" data-kind="video" data-name="${esc(b.name)}" data-dur="${b.duration}" data-url="${esc(b.url)}">
            <div class="oc-asset-th">🌌<span class="oc-asset-dur">Loop</span></div>
            <span class="oc-asset-title">${esc(b.name)}</span><span class="oc-asset-add">+</span>
          </button>`).join("")}</div>` : ""}`;
      return;
    }

    if (t === "sounds") {
      box.innerHTML = `
        <h3><span>Royalty-Free Music</span><button type="button" class="oc-btn" data-oc="upload">${iconSvg("up")}Import Audio</button></h3>
        <div class="oc-list">${(OC.media.bgm || []).map(b => `
          <div class="oc-row-item"><div><b>🎵 ${esc(b.name)}</b><small>${esc(b.note || "Looping stereo track")}</small></div>
            <button type="button" class="oc-btn primary" data-oc="addsound" data-mid="${esc(b.id)}" data-name="${esc(b.name)}" data-dur="15" data-url="${esc(b.url)}" data-vol="0.25">+ Add</button></div>`).join("")}</div>
        <h3><span>Sound Effects (SFX)</span></h3>
        <div class="oc-list">${(OC.media.sfx || []).map(s => `
          <div class="oc-row-item"><div><b>⚡ ${esc(s.name)}</b><small>${esc(s.note)}</small></div>
            <button type="button" class="oc-btn" data-oc="addsound" data-mid="${esc(s.id)}" data-name="${esc(s.name)}" data-dur="${s.duration}" data-url="${esc(s.url)}" data-vol="0.65">+ Add</button></div>`).join("")}</div>`;
      return;
    }

    if (t === "text") {
      const presets = [
        { name: "Viral Hook Pill", text: "WAIT FOR IT 😭", size: 74, color: "#14100E", bg: "#FFFFFF", box: true, y: 18 },
        { name: "Bold Neon Title", text: "GAME CHANGER", size: 88, color: "#FFF000", bg: "#000000", box: false, y: 24 },
        { name: "Lower Third Tag", text: "@creator · Follow for more", size: 46, color: "#FFFFFF", bg: "#1E1612", box: true, y: 84 },
        { name: "Chapter Heading", text: "Part 1 — The Setup", size: 60, color: "#FFFFFF", bg: "#FF8B33", box: true, y: 15 },
      ];
      box.innerHTML = `
        <h3><span>Text &amp; Titles</span></h3>
        <p class="oc-drawer-sub">Add styled text layers onto Track T1 and drag them directly on the preview canvas.</p>
        <div class="oc-list">${presets.map((p, idx) => `
          <div class="oc-row-item"><div><b>${esc(p.name)}</b><small>"${esc(p.text)}"</small></div>
            <button type="button" class="oc-btn primary" data-oc="addtext" data-idx="${idx}">+ Add</button></div>`).join("")}</div>`;
      box.querySelectorAll("[data-oc=addtext]").forEach(btn => {
        btn.onclick = () => {
          const p = presets[Number(btn.dataset.idx) || 0];
          addItemToTrack({ kind: "text", track: "T1", name: p.name, text: p.text, font_size: p.size, color: p.color, bg_color: p.bg, bg_box: p.box, y: p.y, duration: 4 });
        };
      });
      return;
    }

    if (t === "stickers") {
      box.innerHTML = `
        <h3><span>Stickers, Emoji &amp; Callouts</span></h3>
        <div class="oc-asset-grid">${(OC.media.stickers || []).map(s => `
          <button type="button" class="oc-asset" data-oc="addsticker" data-sid="${esc(s.id)}" data-label="${esc(s.label)}">
            <div class="oc-asset-th" style="font-size:26px">${esc(s.glyph)}</div>
            <span class="oc-asset-title">${esc(s.label)}</span><span class="oc-asset-add">+</span>
          </button>`).join("")}</div>`;
      return;
    }

    if (t === "effects") {
      const sel = primarySelected();
      box.innerHTML = `
        <h3><span>Visual Effects</span></h3>
        <p class="oc-drawer-sub">${sel ? `Applying to selected clip: <b>${esc(sel.name)}</b>` : "Select a video or image clip on the timeline to apply an effect."}</p>
        <div class="oc-asset-grid">${(OC.media.effects || []).map(ef => `
          <button type="button" class="oc-asset" data-oc="seteffect" data-ef="${esc(ef)}" ${!sel ? "disabled" : ""}>
            <div class="oc-asset-th" style="font-size:13px;font-weight:700;color:${sel?.effect === ef ? "var(--brand)" : "var(--frame-text)"}">${esc(ef.replace("_", " ").toUpperCase())}</div>
            <span class="oc-asset-title">${sel?.effect === ef ? "✓ Active" : "Apply"}</span>
          </button>`).join("")}</div>`;
      return;
    }

    if (t === "transitions") {
      const sel = primarySelected();
      box.innerHTML = `
        <h3><span>Clip Transitions (xfade)</span></h3>
        <p class="oc-drawer-sub">${sel ? `Entry transition for <b>${esc(sel.name)}</b>` : "Select a clip on the timeline to set its entry transition."}</p>
        <div class="oc-asset-grid">${(OC.media.transitions || []).map(tr => `
          <button type="button" class="oc-asset" data-oc="settrans" data-tr="${esc(tr)}" ${!sel ? "disabled" : ""}>
            <div class="oc-asset-th" style="font-size:12px;font-weight:700;color:${sel?.transition_in === tr ? "var(--brand)" : "var(--frame-text)"}">${esc(tr.toUpperCase())}</div>
            <span class="oc-asset-title">${sel?.transition_in === tr ? "✓ Active" : "Use transition"}</span>
          </button>`).join("")}</div>`;
      return;
    }

    if (t === "captions") {
      const capItem = (OC.proj.items || []).find(i => i.kind === "caption");
      const curLang = OC.capLang || "en";
      box.innerHTML = `
        <h3><span>Auto Speech Captions</span></h3>
        <p class="oc-drawer-sub">Transcribe your timeline's main video/audio locally using PeakCut's English or Sinhala / Whisper speech models.</p>
        <div class="oc-field"><span>Language</span>
          <select id="oc_cap_lang">
            <option value="en"${curLang === "en" ? " selected" : ""}>English</option>
            <option value="si"${curLang === "si" ? " selected" : ""}>Sinhala · සිංහල</option>
            <option value="auto"${curLang === "auto" ? " selected" : ""}>Auto-detect (99+ languages)</option>
            <option value="ta"${curLang === "ta" ? " selected" : ""}>Tamil · தமிழ்</option>
            <option value="hi"${curLang === "hi" ? " selected" : ""}>Hindi · हिन्दी</option>
            <option value="es"${curLang === "es" ? " selected" : ""}>Spanish · Español</option>
          </select>
        </div>
        <button type="button" class="oc-btn primary" data-oc="autocap">${iconSvg("bolt")}Generate Auto Captions</button>
        ${capItem && capItem.words?.length ? `
          <h3><span>Caption Words (${capItem.words.length})</span></h3>
          <div class="oc-list" style="max-height:280px;overflow-y:auto">
            ${capItem.words.slice(0, 80).map((w, wi) => `
              <div class="oc-row-item" style="padding:5px 8px">
                <span style="font-size:11.5px"><b>${esc(w.w)}</b> <small>${w.s.toFixed(1)}s</small></span>
                <div style="display:flex;gap:4px">
                  <button type="button" class="oc-btn ${w.hl ? "on" : ""}" style="height:24px;padding:0 6px" data-oc="capwordhl" data-wi="${wi}">★</button>
                  <button type="button" class="oc-btn" style="height:24px;padding:0 6px" data-oc="capwordedit" data-wi="${wi}">Edit</button>
                </div>
              </div>`).join("")}
          </div>` : ""}`;
      return;
    }

    if (t === "adjustment") {
      const adj = OC.proj.adjustments || {};
      box.innerHTML = `
        <h3><span>Master Color Grading &amp; LUTs</span><button type="button" class="oc-btn" data-oc="resetadj">Reset</button></h3>
        <div class="oc-field"><span>LUT Preset</span>
          <select id="oc_g_lut">${(OC.media.luts || []).map(l => `<option value="${esc(l)}"${adj.lut === l ? " selected" : ""}>${esc(l.replace("_", " ").toUpperCase())}</option>`).join("")}</select>
        </div>
        ${[
          ["brightness", "Brightness", -0.4, 0.4, 0.02, adj.brightness ?? 0],
          ["contrast", "Contrast", 0.5, 2.0, 0.05, adj.contrast ?? 1],
          ["saturation", "Saturation", 0, 2.5, 0.05, adj.saturation ?? 1],
          ["gamma", "Gamma", 0.5, 2.0, 0.05, adj.gamma ?? 1],
          ["temperature", "Warmth", -40, 40, 2, adj.temperature ?? 0],
          ["vignette", "Vignette", 0, 1, 0.05, adj.vignette ?? 0],
          ["sharpen", "Sharpen", 0, 2, 0.1, adj.sharpen ?? 0],
          ["grain", "Film Grain", 0, 30, 1, adj.grain ?? 0],
        ].map(([k, lbl, lo, hi, st, val]) => `
          <div class="oc-field"><span>${lbl}</span>
            <input type="range" min="${lo}" max="${hi}" step="${st}" value="${val}" data-gadj="${k}">
            <b>${Number(val).toFixed(2).replace(/\.00$/, "")}</b>
          </div>`).join("")}`;
      return;
    }

    if (t === "settings") {
      const c = OC.proj.canvas || {};
      box.innerHTML = `
        <h3><span>Canvas &amp; Project Settings</span></h3>
        <div class="oc-field"><span>Aspect Ratio</span>
          <select id="oc_set_aspect">${ASPECTS.map(a => `<option value="${a}"${c.aspect === a ? " selected" : ""}>${a}</option>`).join("")}</select>
        </div>
        <div class="oc-field"><span>Frame Rate</span>
          <select id="oc_set_fps">${[24, 30, 60].map(f => `<option value="${f}"${Number(c.fps) === f ? " selected" : ""}>${f} FPS</option>`).join("")}</select>
        </div>
        <div class="oc-field"><span>Background</span>
          <input type="color" id="oc_set_bg" value="${esc(c.bg_color || "#0E0B09")}" style="width:56px;height:28px;border:0;background:none;cursor:pointer">
        </div>
        <div class="oc-insp-sec" style="margin-top:8px">
          <h4>Keyboard Shortcuts</h4>
          <p class="oc-drawer-sub"><b>Space</b> Play/Pause · <b>S</b> Split clip · <b>M</b> Add marker · <b>D</b> Duplicate · <b>Del</b> Remove · <b>Ctrl/⌘+Z</b> Undo</p>
        </div>`;
    }
  }

  function renderInspector() {
    const box = document.getElementById("oc_insp");
    if (!box || !OC.proj) return;
    const sel = primarySelected();
    if (!sel) {
      box.innerHTML = `
        <div class="oc-insp-sec">
          <h4>Inspector</h4>
          <p class="oc-drawer-sub">Click any clip on the timeline or preview canvas to adjust transform, keyframes, speed, audio, masks, and effects.</p>
        </div>
        ${OC.proj.export?.url ? `
          <div class="oc-insp-sec">
            <h4>Last Export</h4>
            <p class="oc-drawer-sub">${esc(OC.proj.export.aspect)} · ${OC.proj.export.duration}s · GPU (${esc(OC.proj.export.encoder || "h264")})</p>
            <a class="oc-btn primary" href="${esc(OC.proj.export.url)}?download=1">${iconSvg("down")}Download MP4</a>
          </div>` : ""}`;
      return;
    }

    const isVisual = ["video", "image", "text", "sticker", "caption"].includes(sel.kind);
    const hasAudio = sel.kind === "video" || sel.kind === "audio";
    const mask = sel.mask || { shape: "none", x: 0, y: 0, w: 100, h: 100, radius: 0, invert: false };

    box.innerHTML = `
      <div class="oc-insp-sec">
        <h4><span>${esc(sel.kind.toUpperCase())} · ${esc(sel.track)}</span>
          <button type="button" class="oc-btn danger" style="height:24px;padding:0 8px" data-oc="del">Delete</button></h4>
        <div class="oc-field"><span>Start (s)</span><input type="number" step="0.1" min="0" value="${sel.start}" data-iprop="start"></div>
        <div class="oc-field"><span>Length (s)</span><input type="number" step="0.1" min="0.2" value="${sel.duration}" data-iprop="duration"></div>
        ${["video", "audio"].includes(sel.kind) ? `
          <div class="oc-field"><span>Speed</span>
            <input type="range" min="0.25" max="4" step="0.05" value="${sel.speed || 1}" data-iprop="speed">
            <b>${Number(sel.speed || 1).toFixed(2)}x</b>
          </div>` : ""}
      </div>

      ${sel.kind === "text" ? `
        <div class="oc-insp-sec">
          <h4>Text Style</h4>
          <div class="oc-field"><textarea rows="2" style="width:100%" data-iprop="text">${esc(sel.text)}</textarea></div>
          <div class="oc-field"><span>Font</span>
            <select data-iprop="font">${(OC.media.fonts || ["Poppins ExtraBold"]).map(f => `<option value="${esc(f)}"${sel.font === f ? " selected" : ""}>${esc(f)}</option>`).join("")}</select>
          </div>
          <div class="oc-field"><span>Size</span><input type="range" min="24" max="180" step="2" value="${sel.font_size || 72}" data-iprop="font_size"><b>${sel.font_size || 72}</b></div>
          <div class="oc-field"><span>Color</span><input type="color" value="${esc(sel.color || "#FFFFFF")}" data-iprop="color">
            <span>Box</span><input type="checkbox" ${sel.bg_box ? "checked" : ""} data-iprop="bg_box">
            <input type="color" value="${esc(sel.bg_color || "#14100E")}" data-iprop="bg_color"></div>
        </div>` : ""}

      ${isVisual ? `
        <div class="oc-insp-sec">
          <h4><span>Transform &amp; Keyframes</span>
            <button type="button" class="oc-btn" style="height:23px;padding:0 7px;font-size:11px" data-oc="addkf">◆ +Keyframe</button></h4>
          ${["video", "image"].includes(sel.kind) ? `
            <div class="oc-field"><span>Split Slot</span>
              <select data-iprop="slot">
                <option value="full"${(sel.slot || "full") === "full" ? " selected" : ""}>Full Canvas (Free)</option>
                <option value="top"${sel.slot === "top" ? " selected" : ""}>⬆ Top Half (Above)</option>
                <option value="bottom"${sel.slot === "bottom" ? " selected" : ""}>⬇ Bottom Half (Below)</option>
              </select>
            </div>` : ""}
          <div class="oc-field"><span>Pos X %</span><input type="range" min="-20" max="120" step="0.5" value="${sel.x ?? 50}" data-iprop="x"><b>${Math.round(sel.x ?? 50)}%</b></div>
          <div class="oc-field"><span>Pos Y %</span><input type="range" min="-20" max="120" step="0.5" value="${sel.y ?? 50}" data-iprop="y"><b>${Math.round(sel.y ?? 50)}%</b></div>
          <div class="oc-field"><span>Scale</span><input type="range" min="0.1" max="3.0" step="0.02" value="${sel.scale ?? 1}" data-iprop="scale"><b>${Math.round((sel.scale ?? 1) * 100)}%</b></div>
          <div class="oc-field"><span>Rotate</span><input type="range" min="-180" max="180" step="1" value="${sel.rotation ?? 0}" data-iprop="rotation"><b>${Math.round(sel.rotation ?? 0)}°</b></div>
          <div class="oc-field"><span>Opacity</span><input type="range" min="0" max="1" step="0.02" value="${sel.opacity ?? 1}" data-iprop="opacity"><b>${Math.round((sel.opacity ?? 1) * 100)}%</b></div>
          <div class="oc-field"><span>Flip</span>
            <div style="display:flex;gap:6px">
              <button type="button" class="oc-btn ${sel.flip_h ? "on" : ""}" style="height:25px" data-oc="fliph">Flip H</button>
              <button type="button" class="oc-btn ${sel.flip_v ? "on" : ""}" style="height:25px" data-oc="flipv">Flip V</button>
            </div>
          </div>
          ${(sel.keyframes || []).length ? `
            <div class="oc-field"><span>Curve</span>
              <select data-oc-kfease>
                ${["linear", "ease_in", "ease_out", "ease_in_out"].map(e => `<option value="${e}"${sel.keyframes[sel.keyframes.length - 1]?.easing === e ? " selected" : ""}>${e.replace(/_/g, "-")}</option>`).join("")}
              </select>
            </div>
            <div class="oc-kf-list">${sel.keyframes.map((k, ki) => `
              <span class="oc-kf-pill" data-oc="seekkf" data-t="${sel.start + k.t}">◆ +${k.t.toFixed(1)}s <i data-oc="delkf" data-ki="${ki}">×</i></span>`).join("")}</div>` : ""}
        </div>` : ""}

      ${hasAudio ? `
        <div class="oc-insp-sec">
          <h4>Audio</h4>
          <div class="oc-field"><span>Volume</span><input type="range" min="0" max="2" step="0.05" value="${sel.volume ?? 1}" data-iprop="volume"><b>${Math.round((sel.volume ?? 1) * 100)}%</b></div>
          <div class="oc-field"><span>Fade In</span><input type="range" min="0" max="3" step="0.1" value="${sel.fade_in || 0}" data-iprop="fade_in"><b>${(sel.fade_in || 0).toFixed(1)}s</b></div>
          <div class="oc-field"><span>Fade Out</span><input type="range" min="0" max="3" step="0.1" value="${sel.fade_out || 0}" data-iprop="fade_out"><b>${(sel.fade_out || 0).toFixed(1)}s</b></div>
          ${sel.kind === "video" ? `<button type="button" class="oc-btn" data-oc="detach">Separate Audio to Track A1</button>` : ""}
        </div>` : ""}

      ${["video", "image"].includes(sel.kind) ? `
        <div class="oc-insp-sec">
          <h4>Shape Mask</h4>
          <div class="oc-field"><span>Shape</span>
            <select data-mask="shape">
              <option value="none"${mask.shape === "none" ? " selected" : ""}>None</option>
              <option value="rect"${mask.shape === "rect" ? " selected" : ""}>Rectangle / Rounded</option>
              <option value="circle"${mask.shape === "circle" ? " selected" : ""}>Circle / Ellipse</option>
            </select>
          </div>
          ${mask.shape !== "none" ? `
            <div class="oc-field"><span>Width %</span><input type="range" min="10" max="100" step="1" value="${mask.w}" data-mask="w"><b>${mask.w}%</b></div>
            <div class="oc-field"><span>Height %</span><input type="range" min="10" max="100" step="1" value="${mask.h}" data-mask="h"><b>${mask.h}%</b></div>
            <div class="oc-field"><span>Invert</span><input type="checkbox" ${mask.invert ? "checked" : ""} data-mask="invert"></div>` : ""}
        </div>` : ""}`;
  }

  function renderTimeline() {
    const heads = document.getElementById("oc_tl_heads");
    const canvas = document.getElementById("oc_tl_canvas");
    if (!heads || !canvas || !OC.proj) return;

    const total = Math.max(12, projDuration() + 4);
    const widthPx = Math.round(total * OC.pxPerSec) + 80;
    canvas.style.width = widthPx + "px";

    const selTracks = new Set((OC.proj.items || []).filter(i => OC.selIds.has(i.id)).map(i => i.track));

    heads.innerHTML = (OC.proj.tracks || []).map(t => `
      <div class="oc-track-head ${selTracks.has(t.id) ? "sel" : ""}">
        <span title="${esc(t.name)}">${esc(t.name)}</span>
        <div class="oc-track-btns">
          ${["video", "audio"].includes(t.type) ? `<button type="button" class="${t.muted ? "off" : ""}" data-oc="tmute" data-tid="${esc(t.id)}" title="Mute track">M</button>` : ""}
          ${t.type !== "audio" ? `<button type="button" class="${t.hidden ? "off" : ""}" data-oc="thide" data-tid="${esc(t.id)}" title="Hide track">👁</button>` : ""}
        </div>
      </div>`).join("");

    // Ruler ticks
    const stepSec = OC.pxPerSec >= 90 ? 1 : OC.pxPerSec >= 45 ? 2 : 5;
    let ticks = "";
    for (let s = 0; s <= total; s += stepSec) {
      ticks += `<span class="oc-tick" style="left:${Math.round(s * OC.pxPerSec)}px">${fmtTc(s).replace(/\.0$/, "")}</span>`;
    }
    const bms = (OC.proj.bookmarks || []).map((b, bi) =>
      `<span class="oc-bm" style="left:${Math.round(b.t * OC.pxPerSec)}px" title="${esc(b.label)} (${b.t}s)" data-oc="jumpbm" data-bi="${bi}">⚑</span>`
    ).join("");

    const rows = (OC.proj.tracks || []).map(t => {
      const items = (OC.proj.items || []).filter(i => i.track === t.id);
      const clipsHtml = items.map(it => {
        const left = Math.round((Number(it.start) || 0) * OC.pxPerSec);
        const w = Math.max(18, Math.round((Number(it.duration) || 1) * OC.pxPerSec));
        const peaks = getPeaksFor(it);
        const wave = peaks.length
          ? `<span class="oc-clip-wave">${peaks.slice(0, Math.min(80, Math.max(12, Math.floor(w / 4)))).map(p => `<i style="height:${Math.round(p * 100)}%"></i>`).join("")}</span>`
          : "";
        return `<div class="oc-clip k-${esc(it.kind)} ${OC.selIds.has(it.id) ? "on" : ""}" data-cid="${esc(it.id)}" style="left:${left}px;width:${w}px">
          <span class="oc-trim l" data-trim="l"></span>
          ${wave}
          <span class="oc-clip-lbl">${it.transition_in && it.transition_in !== "none" ? "⇄ " : ""}${esc(it.name || it.text || it.kind)}</span>
          <span class="oc-trim r" data-trim="r"></span>
        </div>`;
      }).join("");
      return `<div class="oc-track-row ${selTracks.has(t.id) ? "sel" : ""}" data-track="${esc(t.id)}">${clipsHtml}</div>`;
    }).join("");

    canvas.innerHTML = `<div class="oc-ruler" id="oc_ruler">${ticks}${bms}</div>${rows}<div class="oc-playhead" id="oc_playhead"></div>`;
    updatePlayheadDom();
  }

  function getPeaksFor(it) {
    if (!["video", "audio"].includes(it.kind)) return [];
    const mid = String(it.media_id || "");
    const uploaded = (OC.media.uploads || []).find(u => u.id === mid);
    if (uploaded?.peaks?.length) return uploaded.peaks;
    if (OC.waveCache.has(mid)) return OC.waveCache.get(mid);
    if (mid.startsWith("m-")) {
      OC.waveCache.set(mid, []);
      ocApi(`/api/editor/media/${encodeURIComponent(mid)}/waveform?bins=64`).then(r => {
        if (r?.peaks) { OC.waveCache.set(mid, r.peaks); renderTimeline(); }
      }).catch(() => {});
    }
    return [];
  }

  function updatePlayheadDom() {
    const ph = document.getElementById("oc_playhead");
    if (ph) ph.style.left = Math.round(OC.time * OC.pxPerSec) + "px";
    const tc = document.getElementById("oc_tc");
    if (tc) tc.innerHTML = `${fmtTc(OC.time)} <span>/ ${fmtTc(projDuration())}</span>`;
  }

  function renderTopBar() {
    const pick = document.getElementById("oc_proj_pick");
    if (pick && OC.proj) {
      pick.innerHTML = (OC.projects || []).map(p =>
        `<option value="${esc(p.id)}"${p.id === OC.proj.id ? " selected" : ""}>${esc(p.name)} (${esc(p.aspect)})</option>`
      ).join("");
    }
    const nm = document.getElementById("oc_proj_name");
    if (nm && OC.proj && document.activeElement !== nm) nm.value = OC.proj.name || "";
    const seg = document.getElementById("oc_aspect_seg");
    if (seg && OC.proj) {
      const cur = OC.proj.canvas?.aspect || "9:16";
      seg.querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.asp === cur));
    }
  }

  function renderAll() {
    if (!OC.mounted || !OC.proj) return;
    renderTopBar();
    document.querySelectorAll(".oc-tab").forEach(b => b.classList.toggle("on", b.dataset.tab === OC.tab));
    renderDrawer();
    renderInspector();
    renderTimeline();
    drawCanvas();
  }

  /* ============================================================ Pointer Interactions (Timeline & Canvas) */
  function wireInteractions(root) {
    // 1. Timeline ruler scrub
    root.addEventListener("pointerdown", e => {
      const ruler = e.target.closest("#oc_ruler");
      if (ruler && !e.target.closest("[data-oc=jumpbm]")) {
        e.preventDefault();
        const scrollBox = document.getElementById("oc_tl_scroll");
        const scrub = ev => {
          const r = ruler.getBoundingClientRect();
          const x = ev.clientX - r.left;
          seekTo(Math.max(0, x / OC.pxPerSec));
        };
        scrub(e);
        const up = () => {
          window.removeEventListener("pointermove", scrub);
          window.removeEventListener("pointerup", up);
        };
        window.addEventListener("pointermove", scrub);
        window.addEventListener("pointerup", up);
        return;
      }

      // 2. Timeline clip drag / trim / multi-select
      const clipEl = e.target.closest(".oc-clip");
      if (clipEl && OC.proj) {
        e.preventDefault();
        const cid = clipEl.dataset.cid;
        const it = (OC.proj.items || []).find(x => x.id === cid);
        if (!it) return;
        if (e.shiftKey || e.ctrlKey || e.metaKey) {
          if (OC.selIds.has(cid)) OC.selIds.delete(cid); else OC.selIds.add(cid);
        } else if (!OC.selIds.has(cid)) {
          OC.selIds = new Set([cid]);
        }
        renderInspector();
        renderDrawer();
        drawCanvas();

        const trimSide = e.target.closest("[data-trim]")?.dataset.trim || "";
        const x0 = e.clientX;
        const origStart = Number(it.start) || 0;
        const origDur = Number(it.duration) || 2;
        const origIn = Number(it.in_point) || 0;
        let moved = false;

        const snapPoints = [0, OC.time];
        if (OC.snap) {
          for (const other of OC.proj.items || []) {
            if (other.id !== it.id) snapPoints.push(other.start, other.start + other.duration);
          }
          for (const bm of OC.proj.bookmarks || []) snapPoints.push(bm.t);
        }
        const snapT = t => {
          if (!OC.snap) return t;
          const thresh = 7 / OC.pxPerSec;
          for (const sp of snapPoints) {
            if (Math.abs(sp - t) <= thresh) return sp;
          }
          return t;
        };

        const move = ev => {
          const dt = (ev.clientX - x0) / OC.pxPerSec;
          if (!moved && Math.abs(ev.clientX - x0) > 2) {
            pushUndo();
            moved = true;
          }
          if (!moved) return;
          if (trimSide === "l") {
            const maxDelta = origDur - 0.25;
            const nextStart = snapT(clamp(origStart + dt, 0, origStart + maxDelta));
            const actualDt = nextStart - origStart;
            it.start = Math.round(nextStart * 100) / 100;
            it.duration = Math.round((origDur - actualDt) * 100) / 100;
            it.in_point = Math.max(0, Math.round((origIn + actualDt * (it.speed || 1)) * 100) / 100);
          } else if (trimSide === "r") {
            const endT = snapT(Math.max(origStart + 0.25, origStart + origDur + dt));
            it.duration = Math.round((endT - origStart) * 100) / 100;
          } else {
            it.start = Math.round(snapT(Math.max(0, origStart + dt)) * 100) / 100;
            // Check if dragged vertically onto another compatible track
            const under = document.elementFromPoint(ev.clientX, ev.clientY)?.closest(".oc-track-row");
            if (under && under.dataset.track) {
              const targetTrack = (OC.proj.tracks || []).find(tr => tr.id === under.dataset.track);
              if (targetTrack && ((targetTrack.type === "video" && ["video", "image"].includes(it.kind)) || targetTrack.type === it.kind)) {
                it.track = targetTrack.id;
              }
            }
          }
          renderTimeline();
          renderInspector();
          drawCanvas();
        };
        const up = () => {
          window.removeEventListener("pointermove", move);
          window.removeEventListener("pointerup", up);
          if (moved) scheduleSave();
          else renderTimeline();
        };
        window.addEventListener("pointermove", move);
        window.addEventListener("pointerup", up);
        return;
      }

      // 3. Canvas direct drag-to-position for overlays
      if (e.target.id === "oc_canvas" && OC.proj) {
        const cvs = e.target;
        const r = cvs.getBoundingClientRect();
        const pxPct = ((e.clientX - r.left) / r.width) * 100;
        const pyPct = ((e.clientY - r.top) / r.height) * 100;
        // Find topmost active visual item near click, or currently selected active item
        const active = (OC.proj.items || []).filter(it =>
          it.kind !== "audio" && OC.time >= it.start && OC.time <= it.start + it.duration
        );
        const hit = [...active].reverse().find(it =>
          Math.abs((it.x ?? 50) - pxPct) < 28 && Math.abs((it.y ?? 50) - pyPct) < 22
        ) || primarySelected();
        if (!hit) return;
        OC.selIds = new Set([hit.id]);
        renderTimeline();
        renderInspector();
        const x0 = e.clientX, y0 = e.clientY, startX = hit.x ?? 50, startY = hit.y ?? 50;
        let dragged = false;
        const move = ev => {
          if (!dragged && Math.hypot(ev.clientX - x0, ev.clientY - y0) > 2) {
            pushUndo();
            dragged = true;
          }
          if (!dragged) return;
          let nx = startX + ((ev.clientX - x0) / r.width) * 100;
          let ny = startY + ((ev.clientY - y0) / r.height) * 100;
          if (Math.abs(nx - 50) < 2) nx = 50;
          if (Math.abs(ny - 50) < 2) ny = 50;
          hit.x = Math.round(clamp(nx, -50, 150) * 10) / 10;
          hit.y = Math.round(clamp(ny, -50, 150) * 10) / 10;
          drawCanvas();
          renderInspector();
        };
        const up = () => {
          window.removeEventListener("pointermove", move);
          window.removeEventListener("pointerup", up);
          if (dragged) scheduleSave();
        };
        window.addEventListener("pointermove", move);
        window.addEventListener("pointerup", up);
      }
    });

    // Click actions
    root.addEventListener("click", async e => {
      const tabBtn = e.target.closest(".oc-tab");
      if (tabBtn) {
        OC.tab = tabBtn.dataset.tab;
        renderAll();
        return;
      }
      const aspBtn = e.target.closest("[data-asp]");
      if (aspBtn && OC.proj) {
        pushUndo();
        const asp = aspBtn.dataset.asp;
        const [w, h] = CANVAS_DIMS[asp] || [1080, 1920];
        OC.proj.canvas = { ...OC.proj.canvas, aspect: asp, width: w, height: h };
        scheduleSave();
        renderAll();
        return;
      }

      const actEl = e.target.closest("[data-oc]");
      if (!actEl) return;
      const act = actEl.dataset.oc;

      if (act === "play") return setPlay(!OC.playing);
      if (act === "stepb") return seekTo(OC.time - 1 / (OC.proj?.canvas?.fps || 30));
      if (act === "stepf") return seekTo(OC.time + 1 / (OC.proj?.canvas?.fps || 30));
      if (act === "split") return splitAtPlayhead();
      if (act === "del") return deleteSelected();
      if (act === "dup") return duplicateSelected();
      if (act === "detach") return detachAudioFromSelected();
      if (act === "bookmark") return toggleBookmark();
      if (act === "undo") return undo();
      if (act === "redo") return redo();
      if (act === "snap") {
        OC.snap = !OC.snap;
        actEl.classList.toggle("on", OC.snap);
        return;
      }
      if (act === "addkf") return addKeyframeAtPlayhead();
      if (act === "delkf") {
        e.stopPropagation();
        const sel = primarySelected();
        if (sel && sel.keyframes) {
          pushUndo();
          sel.keyframes.splice(Number(actEl.dataset.ki), 1);
          scheduleSave();
          renderInspector();
        }
        return;
      }
      if (act === "seekkf") return seekTo(Number(actEl.dataset.t) || 0);
      if (act === "jumpbm") {
        const bm = OC.proj?.bookmarks?.[Number(actEl.dataset.bi)];
        if (bm) seekTo(bm.t);
        return;
      }
      if (act === "fliph" || act === "flipv") {
        const sel = primarySelected();
        if (!sel) return;
        pushUndo();
        if (act === "fliph") sel.flip_h = !sel.flip_h; else sel.flip_v = !sel.flip_v;
        scheduleSave();
        renderInspector();
        drawCanvas();
        return;
      }
      if (act === "tmute" || act === "thide") {
        const tr = (OC.proj?.tracks || []).find(x => x.id === actEl.dataset.tid);
        if (!tr) return;
        pushUndo();
        if (act === "tmute") tr.muted = !tr.muted; else tr.hidden = !tr.hidden;
        scheduleSave();
        syncMediaToTime(false);
        renderAll();
        return;
      }
      if (act === "newproj") {
        const p = await ocSend("/api/editor/projects", { name: `Project ${(OC.projects?.length || 0) + 1}` });
        await loadProject(p.id);
        notify("Created new timeline project", "ok");
        return;
      }
      if (act === "delproj") {
        if (!OC.proj) return;
        if (typeof window.ask === "function" && !(await window.ask("Delete this project?", "Its timeline tracks and exports will be removed.", "Delete", true))) return;
        await ocApi(`/api/editor/projects/${encodeURIComponent(OC.proj.id)}`, { method: "DELETE" });
        await initOrLoadLatest();
        return;
      }
      if (act === "upload" || act === "uploadslot") {
        const slot = act === "uploadslot" ? (actEl.dataset.slot || "top") : "full";
        const inp = document.createElement("input");
        inp.type = "file";
        inp.accept = act === "uploadslot" ? "video/*,image/*" : "video/*,audio/*,image/*";
        inp.onchange = async () => {
          const f = inp.files?.[0];
          if (!f) return;
          notify(`Uploading ${f.name}…`);
          const fd = new FormData();
          fd.append("file", f);
          try {
            const res = await ocApi("/api/editor/media/upload", { method: "POST", body: fd });
            OC.media = res.media;
            const m = res.item;
            if (slot === "top" || slot === "bottom") {
              if (OC.proj?.canvas?.aspect !== "9:16") {
                OC.proj.canvas = { ...OC.proj.canvas, aspect: "9:16", width: 1080, height: 1920 };
              }
              const targetTrack = slot === "top" ? "V1" : "V2";
              // Replace or place at 0.0s on V1 (top) or V2 (bottom)
              pushUndo();
              OC.proj.items = (OC.proj.items || []).filter(i => !(i.track === targetTrack && i.slot === slot));
              OC.proj.items.push({
                id: uid("it"),
                kind: m.kind,
                track: targetTrack,
                name: (slot === "top" ? "⬆ " : "⬇ ") + m.name,
                media_id: m.id,
                src_url: m.url,
                start: 0,
                duration: m.duration || 10,
                in_point: 0,
                speed: 1,
                volume: slot === "bottom" ? 0 : 1,
                muted: slot === "bottom",
                x: 50,
                y: slot === "top" ? 25 : 75,
                scale: 1,
                slot,
                opacity: 1,
                rotation: 0,
                mask: { shape: "none", x: 0, y: 0, w: 100, h: 100, radius: 0, feather: 0, invert: false },
                keyframes: [],
              });
              scheduleSave();
              renderAll();
              syncMediaToTime(true);
              notify(`Placed "${m.name}" in ${slot === "top" ? "Top Half (V1)" : "Bottom Half (V2, muted — unmute in Inspector anytime)"}!`, "ok");
            } else {
              addItemToTrack({
                kind: m.kind,
                track: m.kind === "audio" ? "A2" : "V1",
                name: m.name,
                media_id: m.id,
                src_url: m.url,
                duration: m.duration,
              });
              notify(`Added "${m.name}" to timeline`, "ok");
            }
          } catch (err) {
            notify(err.message, "bad");
          }
        };
        inp.click();
        return;
      }
      if (act === "applysplit") {
        if (!OC.proj) return;
        const vids = (OC.proj.items || []).filter(i => i.kind === "video" || i.kind === "image");
        if (!vids.length) return notify("Upload or add two videos first (or click ⬆ Top Video & ⬇ Bottom Video).");
        pushUndo();
        if (OC.proj.canvas?.aspect !== "9:16") {
          OC.proj.canvas = { ...OC.proj.canvas, aspect: "9:16", width: 1080, height: 1920 };
        }
        vids[0].track = "V1";
        vids[0].slot = "top";
        vids[0].start = 0;
        if (vids[1]) {
          vids[1].track = "V2";
          vids[1].slot = "bottom";
          vids[1].start = 0;
        }
        scheduleSave();
        renderAll();
        notify(vids[1] ? "Stacked Video 1 on Top (V1) and Video 2 on Bottom (V2)!" : "Placed Video 1 on Top Half — now add or upload a 2nd video for Bottom Half!", "ok");
        return;
      }
      if (act === "addmedia") {
        const kind = actEl.dataset.kind || "video";
        addItemToTrack({
          kind,
          track: kind === "audio" ? "A2" : "V1",
          name: actEl.dataset.name || "Media",
          media_id: actEl.dataset.mid,
          src_url: actEl.dataset.url || "",
          duration: Number(actEl.dataset.dur) || 5,
        });
        return;
      }
      if (act === "addsound") {
        addItemToTrack({
          kind: "audio",
          track: "A2",
          name: actEl.dataset.name || "Audio",
          media_id: actEl.dataset.mid,
          src_url: actEl.dataset.url || "",
          duration: Math.min(projDuration() || 15, Number(actEl.dataset.dur) || 15),
          volume: Number(actEl.dataset.vol) || 0.3,
        });
        return;
      }
      if (act === "addsticker") {
        addItemToTrack({
          kind: "sticker",
          track: "S1",
          name: actEl.dataset.label || "Sticker",
          sticker_id: actEl.dataset.sid || "fire",
          font_size: 92,
          duration: 3.5,
          x: 75,
          y: 25,
        });
        return;
      }
      if (act === "seteffect") {
        const sel = primarySelected();
        if (!sel) return;
        pushUndo();
        sel.effect = actEl.dataset.ef;
        scheduleSave();
        renderAll();
        return;
      }
      if (act === "settrans") {
        const sel = primarySelected();
        if (!sel) return;
        pushUndo();
        sel.transition_in = actEl.dataset.tr;
        scheduleSave();
        renderAll();
        return;
      }
      if (act === "autocap") {
        if (!OC.proj) return;
        const capLang = document.getElementById("oc_cap_lang")?.value || OC.capLang || "en";
        OC.capLang = capLang;
        actEl.disabled = true;
        actEl.textContent = "Transcribing…";
        try {
          await ocSend(`/api/editor/projects/${encodeURIComponent(OC.proj.id)}`, OC.proj, "PUT");
          OC.proj = await ocSend(`/api/editor/projects/${encodeURIComponent(OC.proj.id)}/captions`, { lang: capLang });
          notify("Auto captions added to Track C1!", "ok");
          renderAll();
        } catch (err) {
          notify(err.message, "bad");
          renderDrawer();
        }
        return;
      }
      if (act === "capwordhl" || act === "capwordedit") {
        const cap = (OC.proj?.items || []).find(i => i.kind === "caption");
        const w = cap?.words?.[Number(actEl.dataset.wi)];
        if (!w) return;
        pushUndo();
        if (act === "capwordhl") w.hl = !w.hl;
        else {
          const nw = prompt("Edit caption word:", w.w);
          if (nw !== null && nw.trim()) w.w = nw.trim();
        }
        scheduleSave();
        renderDrawer();
        drawCanvas();
        return;
      }
      if (act === "resetadj") {
        if (!OC.proj) return;
        pushUndo();
        OC.proj.adjustments = { lut: "none", brightness: 0, contrast: 1, saturation: 1, gamma: 1, temperature: 0, vignette: 0, sharpen: 0, blur: 0, grain: 0 };
        scheduleSave();
        renderDrawer();
        drawCanvas();
        return;
      }
      if (act === "export" || act === "exportlib") {
        if (!OC.proj || OC.exporting) return;
        setPlay(false);
        OC.exporting = true;
        actEl.disabled = true;
        const origHtml = actEl.innerHTML;
        actEl.textContent = "Rendering GPU MP4…";
        try {
          const res = await ocSend(`/api/editor/projects/${encodeURIComponent(OC.proj.id)}/export`, {
            project: OC.proj,
            save_to_library: act === "exportlib",
          });
          OC.proj = res.project;
          renderInspector();
          if (act === "exportlib") {
            notify("Exported & saved to All Videos for social scheduling!", "ok");
            if (typeof window.tick === "function") window.tick();
          } else {
            notify(`Export ready (${res.export.encoder})! Downloading MP4…`, "ok");
            const a = document.createElement("a");
            a.href = res.export.url + "?download=1";
            a.download = "";
            document.body.appendChild(a);
            a.click();
            a.remove();
          }
        } catch (err) {
          notify(err.message, "bad");
        } finally {
          OC.exporting = false;
          actEl.disabled = false;
          actEl.innerHTML = origHtml;
        }
      }
    });

    // Inputs & sliders
    root.addEventListener("input", e => {
      const t = e.target;
      if (t.id === "oc_zoom") {
        OC.pxPerSec = Number(t.value) || 65;
        renderTimeline();
        return;
      }
      if (t.id === "oc_proj_name" && OC.proj) {
        OC.proj.name = t.value;
        scheduleSave();
        return;
      }
      if (t.dataset.iprop) {
        const sel = primarySelected();
        if (!sel) return;
        const k = t.dataset.iprop;
        sel[k] = t.type === "checkbox" ? t.checked : (t.type === "range" || t.type === "number") ? Number(t.value) : t.value;
        const b = t.parentElement?.querySelector("b");
        if (b && t.type === "range") {
          b.textContent = k === "speed" ? Number(sel[k]).toFixed(2) + "x"
            : ["scale", "opacity", "volume"].includes(k) ? Math.round(sel[k] * 100) + "%"
            : k === "rotation" ? Math.round(sel[k]) + "°"
            : ["x", "y"].includes(k) ? Math.round(sel[k]) + "%" : sel[k];
        }
        drawCanvas();
        if (["start", "duration", "text"].includes(k)) renderTimeline();
        scheduleSave();
        return;
      }
      if (t.dataset.mask) {
        const sel = primarySelected();
        if (!sel) return;
        sel.mask = sel.mask || { shape: "none", x: 0, y: 0, w: 100, h: 100, radius: 0, invert: false };
        const mk = t.dataset.mask;
        sel.mask[mk] = t.type === "checkbox" ? t.checked : t.tagName === "SELECT" ? t.value : Number(t.value);
        if (t.tagName === "SELECT") renderInspector();
        drawCanvas();
        scheduleSave();
        return;
      }
      if (t.dataset.gadj && OC.proj) {
        OC.proj.adjustments = OC.proj.adjustments || {};
        OC.proj.adjustments[t.dataset.gadj] = Number(t.value);
        const b = t.parentElement?.querySelector("b");
        if (b) b.textContent = Number(t.value).toFixed(2).replace(/\.00$/, "");
        drawCanvas();
        scheduleSave();
      }
    });

    root.addEventListener("change", async e => {
      const t = e.target;
      if (t.id === "oc_proj_pick") {
        await loadProject(t.value);
        return;
      }
      if (t.id === "oc_cap_lang") {
        OC.capLang = t.value;
        return;
      }
      if (t.id === "oc_g_lut" && OC.proj) {
        OC.proj.adjustments = { ...(OC.proj.adjustments || {}), lut: t.value };
        drawCanvas();
        scheduleSave();
        return;
      }
      if (t.id === "oc_set_aspect" && OC.proj) {
        const [w, h] = CANVAS_DIMS[t.value] || [1080, 1920];
        OC.proj.canvas = { ...OC.proj.canvas, aspect: t.value, width: w, height: h };
        renderAll();
        scheduleSave();
        return;
      }
      if (t.id === "oc_set_fps" && OC.proj) {
        OC.proj.canvas.fps = Number(t.value) || 30;
        scheduleSave();
        return;
      }
      if (t.id === "oc_set_bg" && OC.proj) {
        OC.proj.canvas.bg_color = t.value;
        drawCanvas();
        scheduleSave();
        return;
      }
      if (t.hasAttribute("data-oc-kfease")) {
        const sel = primarySelected();
        if (sel?.keyframes?.length) {
          sel.keyframes.forEach(k => { k.easing = t.value; });
          scheduleSave();
        }
      }
    });
  }

  /* ============================================================ Keyboard Shortcuts */
  window.addEventListener("keydown", e => {
    if (!OC.mounted || !document.querySelector(".oc-studio")) return;
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;

    const mod = e.metaKey || e.ctrlKey;
    if (e.code === "Space") { e.preventDefault(); setPlay(!OC.playing); }
    else if (e.key === "s" || e.key === "S") { if (!mod) { e.preventDefault(); splitAtPlayhead(); } }
    else if (e.key === "m" || e.key === "M") { e.preventDefault(); toggleBookmark(); }
    else if (e.key === "d" || e.key === "D") { if (!mod) { e.preventDefault(); duplicateSelected(); } }
    else if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); deleteSelected(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); seekTo(OC.time - (e.shiftKey ? 1 : 1 / 30)); }
    else if (e.key === "ArrowRight") { e.preventDefault(); seekTo(OC.time + (e.shiftKey ? 1 : 1 / 30)); }
    else if (mod && e.key.toLowerCase() === "z") { e.preventDefault(); e.shiftKey ? redo() : undo(); }
    else if (mod && e.key.toLowerCase() === "c") {
      const sel = primarySelected();
      if (sel) { OC.clipboard = JSON.parse(JSON.stringify(sel)); notify("Copied clip"); }
    } else if (mod && e.key.toLowerCase() === "v" && OC.clipboard && OC.proj) {
      e.preventDefault();
      pushUndo();
      const copy = JSON.parse(JSON.stringify(OC.clipboard));
      copy.id = uid("it");
      copy.start = Math.round(OC.time * 100) / 100;
      OC.proj.items.push(copy);
      OC.selIds = new Set([copy.id]);
      scheduleSave();
      renderAll();
    }
  });

  /* ============================================================ Mounting & Project Loading */
  async function loadProject(pid) {
    setPlay(false);
    OC.videoEls.clear();
    OC.audioEls.clear();
    OC.undoStack.length = 0;
    OC.redoStack.length = 0;
    const [listRes, mediaRes, proj] = await Promise.all([
      ocApi("/api/editor/projects"),
      ocApi("/api/editor/media"),
      ocApi(`/api/editor/projects/${encodeURIComponent(pid)}`),
    ]);
    OC.projects = listRes.projects || [];
    OC.media = mediaRes;
    OC.proj = proj;
    OC.time = 0;
    OC.selIds = new Set(proj.items?.[0] ? [proj.items[0].id] : []);
    if (typeof window.remember === "function") window.remember("editor", pid, "replace");
    renderAll();
  }

  async function initOrLoadLatest(requestedPid) {
    const [listRes, mediaRes] = await Promise.all([
      ocApi("/api/editor/projects"),
      ocApi("/api/editor/media"),
    ]);
    OC.projects = listRes.projects || [];
    OC.media = mediaRes;
    let targetId = requestedPid && OC.projects.some(p => p.id === requestedPid) ? requestedPid : OC.projects[0]?.id;
    if (!targetId) {
      const created = await ocSend("/api/editor/projects", { name: "My First Timeline" });
      OC.projects.unshift(created);
      targetId = created.id;
    }
    await loadProject(targetId);
  }

  async function mountEditor(container, requestedPid) {
    if (!container) return;
    OC.mounted = true;
    const mainEl = document.getElementById("main");
    if (mainEl) {
      mainEl.scrollTop = 0;
      mainEl.classList.add("oc-lock");
    }
    container.innerHTML = `
      <div class="oc-studio" id="oc_root">
        <div class="oc-top">
          <div class="oc-top-l">
            <select class="oc-proj-pick" id="oc_proj_pick" aria-label="Switch timeline project"></select>
            <input class="oc-proj-name" id="oc_proj_name" placeholder="Project name" aria-label="Project name">
            <button type="button" class="oc-btn" data-oc="newproj" title="New project">+ New</button>
            <button type="button" class="oc-btn icon" data-oc="delproj" title="Delete project">${iconSvg("trash")}</button>
            <small id="oc_save_state" style="font-size:11px;color:var(--frame-dim)">Saved</small>
          </div>
          <div class="oc-top-c">
            <div class="oc-aspect-seg" id="oc_aspect_seg">
              ${ASPECTS.map(a => `<button type="button" data-asp="${a}">${a}</button>`).join("")}
            </div>
          </div>
          <div class="oc-top-r">
            <button type="button" class="oc-btn" data-oc="undo" title="Undo (Ctrl+Z)">↶ Undo</button>
            <button type="button" class="oc-btn" data-oc="redo" title="Redo (Ctrl+Shift+Z)">↷ Redo</button>
            <button type="button" class="oc-btn" data-oc="exportlib" title="Export & save to All Videos for social posting">${iconSvg("send")}Save to Library</button>
            <button type="button" class="oc-btn primary" data-oc="export">${iconSvg("down")}Export MP4</button>
          </div>
        </div>

        <div class="oc-work">
          <aside class="oc-dock">
            <nav class="oc-rail" aria-label="Editor assets">
              ${TABS.map(([k, l, icName]) => `<button type="button" class="oc-tab ${OC.tab === k ? "on" : ""}" data-tab="${k}">${iconSvg(icName)}<span>${l}</span></button>`).join("")}
            </nav>
            <div class="oc-drawer" id="oc_drawer"></div>
          </aside>

          <section class="oc-center">
            <div class="oc-stage-wrap">
              <div class="oc-canvas-box"><canvas id="oc_canvas" width="540" height="960"></canvas></div>
            </div>
            <div class="oc-transport">
              <div class="oc-timecode" id="oc_tc">00:00.0 <span>/ 00:10.0</span></div>
              <div style="display:flex;gap:6px;align-items:center">
                <button type="button" class="oc-btn icon" data-oc="stepb" title="Previous frame (←)">⏮</button>
                <button type="button" class="oc-btn primary icon" id="oc_play_btn" data-oc="play" title="Play / Pause (Space)">${iconSvg("play")}</button>
                <button type="button" class="oc-btn icon" data-oc="stepf" title="Next frame (→)">⏭</button>
              </div>
              <div style="font-size:11px;color:var(--frame-dim)">GPU Hardware Export Ready</div>
            </div>
          </section>

          <aside class="oc-insp" id="oc_insp"></aside>
        </div>

        <section class="oc-tl-panel">
          <div class="oc-tl-bar">
            <div class="oc-tl-tools">
              <button type="button" class="oc-btn" data-oc="split" title="Split clip at playhead (S)">${iconSvg("scissors")}Split</button>
              <button type="button" class="oc-btn" data-oc="dup" title="Duplicate selected clip (D)">${iconSvg("copy")}Duplicate</button>
              <button type="button" class="oc-btn" data-oc="bookmark" title="Add/remove marker (M)">⚑ Marker</button>
              <button type="button" class="oc-btn ${OC.snap ? "on" : ""}" data-oc="snap" title="Toggle magnetic snapping">🧲 Snap</button>
              <button type="button" class="oc-btn danger" data-oc="del" title="Delete selected (Del)">${iconSvg("trash")}Delete</button>
            </div>
            <div class="oc-tl-zoom">
              <span>Zoom</span>
              <input type="range" id="oc_zoom" min="20" max="180" step="5" value="${OC.pxPerSec}">
            </div>
          </div>
          <div class="oc-tl-body">
            <div class="oc-tl-heads" id="oc_tl_heads"></div>
            <div class="oc-tl-scroll" id="oc_tl_scroll">
              <div class="oc-tl-canvas" id="oc_tl_canvas"></div>
            </div>
          </div>
        </section>
      </div>`;

    // Sync vertical scroll between track headers and timeline canvas, and lock outer page scroll completely
    const sc = document.getElementById("oc_tl_scroll");
    const hd = document.getElementById("oc_tl_heads");
    if (sc && hd) {
      sc.addEventListener("scroll", () => { hd.scrollTop = sc.scrollTop; });
      sc.addEventListener("wheel", e => {
        // Horizontal wheel or Shift+wheel scrolls horizontally across timeline; plain vertical wheel stays locked unless tracks overflow
        if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
          e.preventDefault();
          sc.scrollLeft += (e.deltaX || e.deltaY);
          return;
        }
        if (sc.scrollHeight <= sc.clientHeight + 2) {
          e.preventDefault();
        }
      }, { passive: false });
      hd.addEventListener("wheel", e => {
        e.preventDefault();
        if (sc.scrollHeight > sc.clientHeight + 2) sc.scrollTop += e.deltaY;
      }, { passive: false });
    }
    const ocRoot = container.querySelector("#oc_root");
    ocRoot?.addEventListener("wheel", e => {
      const pane = e.target.closest(".oc-drawer, .oc-insp, .oc-rail, .oc-list");
      if (pane) {
        // Keep scroll strictly inside the pane; prevent scroll chaining when hitting top/bottom
        const atTop = pane.scrollTop <= 0 && e.deltaY < 0;
        const atBot = pane.scrollTop + pane.clientHeight >= pane.scrollHeight - 1 && e.deltaY > 0;
        if (atTop || atBot) e.preventDefault();
        return;
      }
      if (!e.target.closest(".oc-tl-scroll, .oc-tl-heads")) {
        e.preventDefault();
      }
    }, { passive: false });

    wireInteractions(ocRoot);
    try {
      await initOrLoadLatest(requestedPid);
    } catch (err) {
      notify(err.message, "bad");
    }
  }

  function unmountEditor() {
    setPlay(false);
    OC.mounted = false;
    document.getElementById("main")?.classList.remove("oc-lock");
  }

  async function openClipInTimeline(jid, cid) {
    try {
      notify("Opening clip in Timeline Editor…");
      const proj = await ocSend("/api/editor/from-clip", { job: jid, clip: cid });
      const dlg = document.getElementById("clipdlg");
      if (dlg?.open) dlg.close();
      if (typeof window.go === "function") window.go("editor", proj.id);
    } catch (err) {
      notify(err.message, "bad");
    }
  }

  window.addEventListener("resize", () => { if (OC.mounted) drawCanvas(); });

  window.PeakCutEditor = {
    mount: mountEditor,
    unmount: unmountEditor,
    openClip: openClipInTimeline,
    state: OC,
  };
})();

