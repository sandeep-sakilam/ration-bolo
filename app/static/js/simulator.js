// Ration Bolo call simulator. No build step, no libraries.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const state = { session: null, mode: "call", status: null, listening: false, recorder: null,
                  recognition: null, browserLang: "te-IN", ended: true, packs: [] };

  const EXAMPLES = {
    te: ["Avunu", "Kaadu", "Maa shop ki biyyam vachaya?", "Ippudu entha mandi unnaru?",
         "Repu poddhuna book cheyyandi", "Naaku 15 kilolu ichharu", "Hindi lo cheppandi", "Chalu, dhanyavaadalu"],
    hi: ["Haan", "Nahi", "Mera ration aaya kya?", "Kitne log hain?", "Kal subah book karo",
         "Mujhe kam mila", "Telugu mein bolo", "Bas, dhanyavaad"],
    en: ["Yes", "No", "Has rice come?", "How many people are in the queue?", "Book tomorrow morning",
         "I got 15 kg", "Thank you, bye"],
    digits: ["1 0 8 0 4 2 1", "1 0 8 0 5 1 3", "0 6 1 0", "0 7 3 3"],
  };
  const MENU_LABELS = { stock: "Stock", queue: "Queue", book: "Book a slot", complaint: "Short ration",
    dealer_stock_in: "Stock arrived", dealer_stock_out: "Stock finished",
    dealer_machine_down: "Machine down", dealer_machine_up: "Machine working" };

  async function api(path, body) {
    const opts = body instanceof FormData ? { method: "POST", body }
      : { method: body === undefined ? "GET" : "POST", headers: { "Content-Type": "application/json" },
          body: body === undefined ? undefined : JSON.stringify(body) };
    const res = await fetch(path, opts);
    if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
    return res.json();
  }

  function bubble(kind, text, extra) {
    const div = document.createElement("div");
    div.className = `bubble ${kind}`;
    div.textContent = text;
    if (extra && extra.gloss && extra.gloss !== text) {
      const g = document.createElement("span"); g.className = "gloss"; g.textContent = extra.gloss; div.appendChild(g);
    }
    if (extra && extra.meta) {
      const m = document.createElement("span"); m.className = "meta"; m.textContent = extra.meta; div.appendChild(m);
    }
    if (extra && extra.replay) {
      const b = document.createElement("button"); b.type = "button"; b.className = "play";
      b.textContent = state.mode === "whatsapp" ? "▶ Voice note" : "🔊 Replay";
      b.addEventListener("click", extra.replay); div.appendChild(b);
    }
    $("log").appendChild(div);
    $("log").scrollTop = $("log").scrollHeight;
    return div;
  }

  function speak(reply) {
    if (!$("speak").checked) return false;
    stopReply();
    if (reply.audio_url) {
      state.audio = new Audio(reply.audio_url);
      state.audio.onended = () => listenAgain(reply);
      state.audio.play().catch(() => listenAgain(reply));
      return true;
    }
    if (!("speechSynthesis" in window)) return false;
    const u = new SpeechSynthesisUtterance(reply.text);
    u.lang = reply.browser_lang;
    const voice = window.speechSynthesis.getVoices().find((v) => v.lang === reply.browser_lang)
      || window.speechSynthesis.getVoices().find((v) => v.lang.startsWith(reply.language));
    if (voice) u.voice = voice;
    u.rate = 0.95;
    u.onend = () => listenAgain(reply);
    window.speechSynthesis.speak(u);
    return true;
  }

  // Hands-free (F54): after the mic is pressed once, each reply is followed by listening
  // again, so a whole task completes by voice with no further tap. Typing or a key ends it.
  function listenAgain(reply) {
    if (!state.handsFree || state.ended || state.listening || reply.ended) return;
    if (reply.session_id !== state.session) return;
    setTimeout(() => { if (state.handsFree && !state.ended && !state.listening) startListening(); }, 250);
  }

  // Barge-in (F54): pressing the mic while a reply plays stops it and listens at once.
  function stopReply() {
    let stopped = false;
    if (state.audio && !state.audio.paused && !state.audio.ended) { state.audio.pause(); stopped = true; }
    state.audio = null;
    if ("speechSynthesis" in window && (window.speechSynthesis.speaking || window.speechSynthesis.pending)) {
      window.speechSynthesis.cancel(); stopped = true;
    }
    return stopped;
  }

  function render(reply) {
    state.browserLang = reply.browser_lang;
    if (reply.heard && reply.heard.engine && reply.heard.engine !== "text" && reply.heard.engine !== "browser") {
      const heard = reply.heard.text ? `“${reply.heard.text}”` : "(nothing heard)";
      bubble("me", heard, { meta: `heard by ${reply.heard.engine}${reply.heard.error ? " · " + reply.heard.error : ""}` });
    }
    const replay = () => speak(reply);
    const said = bubble("app", reply.text, { gloss: reply.gloss, replay });
    said.lang = reply.browser_lang;  // screen readers pronounce Telugu/Hindi correctly
    const gloss = said.querySelector(".gloss"); if (gloss) gloss.lang = "en";
    addDrawer(said, reply);
    markTasks(reply);
    for (const a of reply.actions || []) {
      const note = {
        booking_created: () => `✅ Booked token ${a.token} · ${a.date} ${a.time}`,
        booking_refused: () => `⛔ Booking refused (${a.reason})`,
        complaint_filed: () => `📝 Complaint ${a.complaint_no} filed (${a.kg_received} of ${a.kg_due} kg)`,
        engine_switched: () => "🔁 Switched to the backup speech engine",
        menu_shown: () => "🔢 Fallback menu shown",
        phone_linked: () => `🔗 This phone is now linked to card ••${a.last4}`,
        report_saved: () => `📣 Report saved (${a.kinds.join(", ")})`,
        checkin: () => `📍 Checked in at the shop (${a.count} in the last hour)`,
        best_time_advice: () => `🕒 Best time: ${a.day} ${a.time}${a.known ? "" : " (usual pattern)"}`,
        language_switched: () => `🌐 Language: ${a.language}`,
        summary_sent: () => "✉ Text summary sent (see dealer outbox)",
        call_ended: () => "Call ended",
        booking_cancelled: () => `🗑 Slot ${a.token} cancelled`,
        two_in_one: () => `➕ Two requests answered: ${a.intents.join(" + ")}`,
        provider_notice: () => a.detail === "use_browser_speech"
          ? "⚠ Speech service busy: using your browser's own recognition for now"
          : `⚠ Speech service slow: switched to ${a.detail.split(":")[1] || "the backup"}`,
      }[a.type];
      if (a.type === "provider_notice" && a.detail === "use_browser_speech") state.forceBrowser = true;
      if (note) bubble("sys", note());
    }
    $("engine-badge").textContent = `engine: ${reply.engine === "backup" ? "backup" : "primary"}`;
    $("engine-badge").className = `badge ${reply.engine === "backup" ? "bad" : "ok"}`;
    showMenu(reply.menu);
    setChips(reply);
    if (!speak(reply)) listenAgain(reply);
    if (reply.ended) finish();
  }

  function showMenu(menu) {
    const box = $("menu");
    box.innerHTML = "";
    box.hidden = !menu;
    if (!menu) return;
    for (const item of menu) {
      const b = document.createElement("button");
      b.type = "button"; b.textContent = `${item.key} · ${MENU_LABELS[item.intent] || item.intent}`;
      b.addEventListener("click", () => sendDigit(item.key));
      box.appendChild(b);
    }
  }

  function setChips(reply) {
    const box = $("chips");
    box.innerHTML = "";
    const lang = (reply.language || "te").slice(0, 2);
    const list = reply.expect === "digits" ? EXAMPLES.digits.concat(EXAMPLES[lang] || []).slice(0, 6)
      : EXAMPLES[lang] || EXAMPLES.te;
    for (const text of list) {
      const b = document.createElement("button");
      b.type = "button"; b.textContent = text;
      b.addEventListener("click", () => sendText(text, "text"));
      box.appendChild(b);
    }
  }

  function setActive(on) {
    state.ended = !on;
    for (const id of ["mic", "textbox", "send", "toggle-keypad", "silence", "checkin", "hangup"]) $(id).disabled = !on;
    $("start").disabled = on;
    $("caller").disabled = on; $("state").disabled = on;
    $("mode-call").disabled = on; $("mode-wa").disabled = on;
  }

  function finish() {
    state.handsFree = false;
    stopListening();
    setActive(false);
    $("meta").textContent = "Call ended · press Start call to call again";
    $("chips").innerHTML = "";
  }

  async function startCall() {
    $("log").innerHTML = "";
    const callerSel = $("caller");
    try {
      const reply = await api("/api/sim/start", { caller: callerSel.value, state: $("state").value, mode: state.mode });
      state.session = reply.session_id;
      setActive(true);
      $("who").textContent = callerSel.options[callerSel.selectedIndex].text;
      $("meta").textContent = state.mode === "whatsapp" ? "WhatsApp chat · voice notes" : "On call · Ration Bolo";
      bubble("sys", state.mode === "whatsapp" ? "WhatsApp chat started" : "Calling Ration Bolo…");
      render(reply);
    } catch (e) { bubble("sys", `Could not start: ${e.message}`); }
  }

  async function sendText(text, engine) {
    if (!state.session || state.ended || !text.trim()) return;
    if (engine !== "browser") state.handsFree = false;
    bubble("me", text, { meta: engine === "browser" ? "heard by browser speech" : "typed" });
    setThinking(true);
    try { render(await api(`/api/sim/${state.session}/text`, { text, engine })); }
    catch (e) { bubble("sys", `Something went wrong, please try again (${e.message.slice(0, 40)})`); }
    finally { setThinking(false); }
  }

  async function sendDigit(key) {
    if (!state.session || state.ended) return;
    state.handsFree = false;
    bubble("me", `⌨ ${key}`, { meta: "keypad" });
    try { render(await api(`/api/sim/${state.session}/digit`, { key })); }
    catch (e) { bubble("sys", `Error: ${e.message}`); }
  }

  async function sendSilence() {
    if (!state.session || state.ended) return;
    bubble("sys", "(8 seconds of silence)");
    render(await api(`/api/sim/${state.session}/silence`, {}));
  }

  async function hangUp() {
    if (!state.session || state.ended) return;
    render(await api(`/api/sim/${state.session}/end`, {}));
  }

  // --- Voice input: server speech engine if configured, else the browser's own. ---
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;

  function useServerSpeech() {
    return !state.forceBrowser && state.status && state.status.server_speech_to_text
      && navigator.mediaDevices && window.MediaRecorder;
  }

  // Microphone problems get a short fix and the call continues by typing (F51).
  const MIC_HELP = {
    "not-allowed": "Microphone blocked: allow it from the lock icon in the address bar, or type below.",
    NotAllowedError: "Microphone blocked: allow it from the lock icon in the address bar, or type below.",
    "service-not-allowed": "Speech recognition is blocked in this browser: type below, or try Chrome.",
    "audio-capture": "No microphone found: plug one in, or type below.",
    NotFoundError: "No microphone found: plug one in, or type below.",
    network: "Speech recognition needs the internet: check the connection, or type below.",
    quiet: "I couldn't hear you: speak a little closer to the microphone, or type below.",
  };
  function micHelp(kind) {
    bubble("sys", MIC_HELP[kind] || "The microphone isn't working right now: type below and the call continues.");
    $("textbox").focus();
  }

  async function startListening() {
    if (state.listening) { stopListening(); return; }
    state.handsFree = true;
    const bargedIn = stopReply();
    if (bargedIn) document.body.dataset.bargeIn = String(Number(document.body.dataset.bargeIn || 0) + 1);
    if (useServerSpeech()) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        const rec = new MediaRecorder(stream);
        const chunks = [];
        rec.ondataavailable = (e) => chunks.push(e.data);
        rec.onstop = async () => {
          stream.getTracks().forEach((t) => t.stop());
          const blob = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
          const form = new FormData(); form.append("file", blob, "speech.webm");
          setThinking(true);
          try { render(await api(`/api/sim/${state.session}/audio`, form)); }
          catch (e) { bubble("sys", `Error: ${e.message}`); }
          finally { setThinking(false); }
        };
        state.recorder = rec; rec.start(); setListening(true, "Listening… sends when you stop talking, or tap to send");
        watchForSilence(stream, rec);
        setTimeout(() => { if (state.recorder === rec && rec.state === "recording") stopListening(); }, 15000);
      } catch (e) { micHelp(e && e.name); }
      return;
    }
    if (!Recognition) {
      bubble("sys", "This browser has no speech recognition. Type what you would say, or use the example phrases.");
      $("textbox").focus(); return;
    }
    const r = new Recognition();
    r.lang = state.browserLang; r.interimResults = false; r.maxAlternatives = 1;
    let got = false;
    r.onresult = (e) => { got = true; sendText(e.results[0][0].transcript, "browser"); };
    r.onerror = (e) => {
      if (e.error === "no-speech") { got = true; micHelp("quiet"); sendSilence(); }
      else if (e.error !== "aborted") micHelp(e.error);
    };
    r.onend = () => { setListening(false); if (!got) { /* nothing heard */ } };
    state.recognition = r; r.start();
    setListening(true, bargedIn ? `Stopped the reply. Listening (${state.browserLang})…` : `Listening (${state.browserLang})…`);
  }

  // End of speech: send by itself once the caller stops talking, so no second tap is needed.
  // The first half second sets the room's noise floor; speech is well above it; after speech,
  // 1.2 s below it sends. Nothing said for 8 s also sends (the server then hears nothing).
  function watchForSilence(stream, rec) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    let ctx;
    try {
      ctx = new AC();
      if (ctx.state === "suspended") ctx.resume().catch(() => {});
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      ctx.createMediaStreamSource(stream).connect(analyser);
      const buf = new Float32Array(analyser.fftSize);
      const started = Date.now();
      const floorSamples = [];
      let floor = 0, loudFrames = 0, spoke = false, quietSince = 0;
      const done = () => { clearInterval(timer); try { ctx.close(); } catch (e) { /* ignore */ } };
      const timer = setInterval(() => {
        if (state.recorder !== rec || rec.state !== "recording") { done(); return; }
        analyser.getFloatTimeDomainData(buf);
        let sum = 0;
        for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
        const rms = Math.sqrt(sum / buf.length);
        const now = Date.now();
        if (now - started < 500) { floorSamples.push(rms); return; }
        if (!floor) floor = Math.max(0.004, Math.min(...floorSamples, 0.05));
        const loud = rms > Math.max(0.02, floor * 3);
        const quiet = rms < Math.max(0.012, floor * 1.8);
        loudFrames = loud ? loudFrames + 1 : 0;
        if (loudFrames >= 2) spoke = true;
        if (spoke && quiet) {
          quietSince = quietSince || now;
          if (now - quietSince >= 1200) { done(); stopListening(); }
        } else if (!quiet) {
          quietSince = 0;
        }
        if (!spoke && now - started > 8000) { done(); stopListening(); }
      }, 100);
    } catch (e) {
      try { if (ctx) ctx.close(); } catch (err) { /* ignore */ }
    }
  }

  function stopListening() {
    if (state.recorder && state.recorder.state === "recording") state.recorder.stop();
    if (state.recognition) { try { state.recognition.stop(); } catch (e) { /* ignore */ } }
    state.recorder = null; state.recognition = null; setListening(false);
  }

  function setListening(on, hint) {
    state.listening = on;
    $("mic").classList.toggle("listening", on);
    $("mic").setAttribute("aria-label", on ? "Stop and send" : "Tap to speak");
    $("mic-hint").textContent = hint || "Tap the mic, or hold it while you speak. Or type below.";
  }

  // --- Mentor-ready simulator (F52): guide, try-it tasks, "What I understood" drawer ---
  const CALLER_LANG = { lakshmi: "te", ramu: "te", family: "te", unknown: "te", salma: "hi", imran: "hi",
                        ravi: "en", meena: "en", dealer108: "te" };
  const TASKS = [
    { id: "stock", title: "Check rice", say: { te: "Maa shop ki biyyam vachaya?", hi: "Mera ration aaya kya?", en: "Has rice come at my shop?" }, means: "Has rice come at my shop?" },
    { id: "queue", title: "Hear the queue", say: { te: "Ippudu entha mandi unnaru?", hi: "Kitne log hain?", en: "How many people are waiting?" }, means: "How many people are in the line now?" },
    { id: "book", title: "Book a slot", say: { te: "Repu poddhuna book cheyyandi", hi: "Kal subah book karo", en: "Book a slot tomorrow morning" }, means: "Book tomorrow morning (then say yes)" },
    { id: "complaint", title: "Report short rations", say: { te: "Naaku 15 kilolu ichharu", hi: "Mujhe 15 kilo mila", en: "I got only 15 kilos" }, means: "I was given only 15 kg (then say yes)" },
    { id: "nearby", title: "Machine down → nearby shop", tip: "On the Dealer dashboard press “Machine down”, then call again and ask about rice.", means: "The app offers a nearby open shop" },
    { id: "level0", title: "Shop with no partner (Level 0)", tip: "Choose Ramu (Telugu) or Imran (Hindi) and ask about rice.", means: "Answered from cardholder reports and public sales data" },
    { id: "dealer", title: "Dealer voice update", tip: "On the Dealer dashboard say or type “Biyyam aipoyindi” (rice finished), then say yes when it is read back.", means: "The dealer updates stock by voice" },
  ];
  function store(kind) {
    try { return window[kind]; } catch (e) { return null; }
  }
  function doneTasks() {
    try { return new Set(JSON.parse(sessionStorage.getItem("rb_tasks") || "[]")); }
    catch (e) { return new Set(); }
  }
  function saveTask(id) {
    const done = doneTasks();
    if (done.has(id)) return;
    done.add(id);
    try { store("sessionStorage").setItem("rb_tasks", JSON.stringify([...done])); } catch (e) { /* ignore */ }
    renderTasks();
  }
  function renderTasks() {
    const list = $("tasks"); if (!list) return;
    try { if (localStorage.getItem("rb_dealer_voice") === "1") saveTaskQuiet("dealer"); } catch (e) { /* ignore */ }
    const done = doneTasks();
    const lang = CALLER_LANG[$("caller").value] || "en";
    list.innerHTML = "";
    let count = 0;
    for (const t of TASKS) {
      const li = document.createElement("li");
      const ok = done.has(t.id); if (ok) count += 1;
      li.className = `task${ok ? " done" : ""}`;
      const tick = document.createElement("span"); tick.className = "tick"; tick.setAttribute("aria-hidden", "true");
      tick.textContent = ok ? "✓" : "";
      const body = document.createElement("div");
      const h = document.createElement("strong"); h.textContent = t.title + (ok ? " (done)" : "");
      body.appendChild(h);
      if (t.say) {
        const b = document.createElement("button"); b.type = "button"; b.className = "say";
        b.textContent = `“${t.say[lang] || t.say.en}”`;
        b.setAttribute("aria-label", `Say: ${t.say[lang] || t.say.en}`);
        b.addEventListener("click", () => trySay(t.say[lang] || t.say.en));
        body.appendChild(b);
      } else {
        const tip = document.createElement("span"); tip.className = "tip"; tip.textContent = t.tip; body.appendChild(tip);
      }
      const m = document.createElement("span"); m.className = "means small"; m.textContent = t.means; body.appendChild(m);
      li.append(tick, body); list.appendChild(li);
    }
    const c = $("tasks-count"); if (c) c.textContent = `${count} of ${TASKS.length} done`;
  }
  function saveTaskQuiet(id) {
    const done = doneTasks(); if (done.has(id)) return;
    done.add(id);
    try { store("sessionStorage").setItem("rb_tasks", JSON.stringify([...done])); } catch (e) { /* ignore */ }
  }
  async function trySay(text) {
    if (!state.session || state.ended) { await startCall(); }
    $("textbox").value = text;
    $("textbox").focus();
  }
  function markTasks(reply) {
    const u = reply.understood || {};
    const kinds = new Set((reply.actions || []).map((a) => a.type));
    if (u.intent === "stock" || (u.intents || []).includes("stock")) saveTask(u.level === 0 ? "level0" : "stock");
    if (u.intent === "queue" || (u.intents || []).includes("queue")) saveTask("queue");
    if (kinds.has("booking_created")) saveTask("book");
    if (kinds.has("complaint_filed")) saveTask("complaint");
    if (kinds.has("nearby_offer")) saveTask("nearby");
  }
  const SOURCE_LABEL = { rules: "rules", "language model fallback": "language-model fallback" };
  function addDrawer(said, reply) {
    const u = reply.understood;
    if (!u) return;
    const d = document.createElement("details"); d.className = "why";
    const s = document.createElement("summary"); s.textContent = "What I understood"; d.appendChild(s);
    const dl = document.createElement("dl");
    const intent = u.intents && u.intents.length > 1 ? u.intents.join(" + ") : (u.intent || (u.yes ? "yes" : u.no ? "no" : "not sure"));
    const slots = Object.entries(u.slots || {}).filter(([, v]) => v !== null && !(Array.isArray(v) && !v.length))
      .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`).join(" · ");
    const rows = [
      ["Heard", `“${u.transcript}”`],
      ["Speech engine", { text: "typed", browser: "browser speech", wispr: "Wispr Flow", sarvam: "Sarvam AI", keypad: "keypad" }[u.engine] || u.engine],
      ["Understood", intent + (slots ? ` (${slots})` : "")],
      ["Confidence", u.confidence !== null && u.confidence !== undefined ? `${Math.round(u.confidence * 100)}%` : "–"],
      ["Decided by", (SOURCE_LABEL[u.source] || u.source) + (u.fallback_ms ? ` (${u.fallback_ms} ms)` : "")],
      ["Data used", (u.data || []).join("; ") || "–"],
      ["Rule", u.rule || "–"],
    ];
    for (const [k, v] of rows) {
      const dt = document.createElement("dt"); dt.textContent = k;
      const dd = document.createElement("dd"); dd.textContent = v; dd.lang = "en";
      dl.append(dt, dd);
    }
    d.appendChild(dl);
    const more = document.createElement("a"); more.href = "/how-it-decides"; more.lang = "en";
    more.textContent = "Every turn of this call: How it decides"; d.appendChild(more);
    said.appendChild(d);
  }
  function setThinking(on) {
    $("phone").classList.toggle("thinking", on);
    if (on) $("mic-hint").textContent = "Thinking…";
    else if (!state.listening) $("mic-hint").textContent = "Tap the mic, or hold it while you speak. Or type below.";
  }
  function initGuide() {
    const guide = $("guide"); if (!guide) return;
    let seen = false;
    try { seen = localStorage.getItem("rb_guide_seen") === "1"; } catch (e) { /* ignore */ }
    guide.hidden = seen;
    $("guide-close").addEventListener("click", () => {
      guide.hidden = true;
      try { localStorage.setItem("rb_guide_seen", "1"); } catch (e) { /* ignore */ }
      $("start").focus();
    });
    $("guide-open").addEventListener("click", () => { guide.hidden = false; $("guide-close").focus(); });
  }

  // --- Setup ---
  function buildKeypad() {
    const pad = $("keypad");
    for (const k of ["1","2","3","4","5","6","7","8","9","*","0","#"]) {
      const b = document.createElement("button"); b.type = "button"; b.textContent = k;
      b.setAttribute("aria-label", `Key ${k}`);
      b.addEventListener("click", () => sendDigit(k));
      pad.appendChild(b);
    }
  }

  function setMode(mode) {
    state.mode = mode;
    $("mode-call").setAttribute("aria-pressed", String(mode === "call"));
    $("mode-wa").setAttribute("aria-pressed", String(mode === "whatsapp"));
    $("phone").classList.toggle("wa", mode === "whatsapp");
    $("start").textContent = mode === "whatsapp" ? "Open WhatsApp chat" : "Start call";
  }

  async function loadStatus() {
    try {
      const s = await api("/api/status");
      state.status = s;
      const missing = s.missing_keys.length;
      const ready = (name) => s.services.find((x) => x.service === name && x.ready);
      const stt = ready("speech_to_text") || ready("speech_to_text_backup");
      const voice = ready("reply_voice");
      $("status-summary").textContent = s.server_speech_to_text
        ? `Speech-to-text: ${stt ? stt.provider : "server"} · reply voice: ${voice ? voice.provider : "browser"}`
          + (missing ? ` · ${missing} keys not set` : "")
        : "Keyless mode: no speech keys set, using your browser's speech recognition and voice (key not set)";
      const hours = s.demo_hours;
      if (hours && hours.mode === "continuous") $("status-summary").textContent += ` · demo shops open ${hours.label}`;
      const list = $("status-list"); list.innerHTML = "";
      for (const svc of s.services) {
        const li = document.createElement("li");
        li.textContent = `${svc.provider}: ${svc.note}`; list.appendChild(li);
      }
      if (s.language_model_fallback) {
        const li = document.createElement("li");
        li.textContent = `Language-model understanding fallback: ${s.language_model_fallback.note}`; list.appendChild(li);
      }
      if (hours) {
        const li = document.createElement("li");
        li.textContent = `Demo shop hours (${hours.mode}): ${hours.label}`; list.appendChild(li);
      }
      for (const [name, ch] of Object.entries(s.channels)) {
        const li = document.createElement("li"); li.textContent = `Channel ${name}: ${ch.ready ? "ready" : ch.note}`; list.appendChild(li);
      }
    } catch (e) { $("status-summary").textContent = "Status unavailable"; }
  }

  async function init() {
    buildKeypad();
    const [callers, packs] = await Promise.all([api("/api/sim/callers"), api("/api/packs")]);
    for (const c of callers) { const o = new Option(c.label, c.id); $("caller").add(o); }
    for (const p of packs) { const o = new Option(p.name + (p.draft ? " (draft)" : ""), p.state); $("state").add(o); }
    $("start").addEventListener("click", startCall);
    $("hangup").addEventListener("click", hangUp);
    // Tap to talk (tap again to send), or hold to talk (release to send). Keyboard: Enter/Space.
    let downAt = 0;
    $("mic").addEventListener("pointerdown", (e) => {
      if ($("mic").disabled || e.button > 0) return;
      if (state.listening) { downAt = 0; stopListening(); return; }  // tap while listening: send
      downAt = Date.now();
      startListening();
    });
    $("mic").addEventListener("pointerup", () => {
      if (downAt && Date.now() - downAt > 450 && state.listening) stopListening();  // held: send
      downAt = 0;
    });
    $("mic").addEventListener("click", (e) => { if (e.detail === 0) startListening(); });
    $("silence").addEventListener("click", sendSilence);
    $("checkin").addEventListener("click", () => sendDigit("9"));
    $("mode-call").addEventListener("click", () => setMode("call"));
    $("mode-wa").addEventListener("click", () => setMode("whatsapp"));
    $("toggle-keypad").addEventListener("click", () => { $("keypad").hidden = !$("keypad").hidden; });
    $("textform").addEventListener("submit", (e) => {
      e.preventDefault(); const t = $("textbox").value; $("textbox").value = ""; sendText(t, "text");
    });
    if ("speechSynthesis" in window) window.speechSynthesis.getVoices();
    initGuide();
    $("caller").addEventListener("change", renderTasks);
    renderTasks();
    await loadStatus();
  }
  init();
})();
