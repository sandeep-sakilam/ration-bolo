(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  };
  const pct = (v) => (v === null || v === undefined ? "–" : `${(v * 100).toFixed(1)}%`);
  const LANG = { te: "Telugu", hi: "Hindi", en: "English", ur: "Urdu", hard: "mixed / noisy" };
  const INTENT = (i) => (i ? i.replace(/_/g, " ") : null);

  function badge(state) {
    const map = { live: ["ok", "live"], degraded: ["bad", "degraded"], off: ["mock", "off"], on: ["ok", "on"] };
    const [cls, word] = map[state] || ["mock", state || "off"];
    return el("span", `badge ${cls}`, word);
  }

  function row(dl, term, value) {
    if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) return;
    dl.append(el("dt", "", term), el("dd", "", Array.isArray(value) ? value.join("; ") : String(value)));
  }

  function slotsText(s) {
    if (!s) return "";
    const out = [];
    if (s.day) out.push(`day: ${s.day}`);
    if (s.session) out.push(`time: ${s.session}`);
    if (s.kilos) out.push(`kilos: ${s.kilos}`);
    if (s.numbers && s.numbers.length) out.push(`numbers: ${s.numbers.join(", ")}`);
    return out.join(" · ");
  }

  function renderTrace(call) {
    const list = $("trace"); list.innerHTML = "";
    if (!call) {
      $("trace-meta").textContent = "No call yet in this browser. Open the call simulator, talk or type a few turns, then come back.";
      const a = el("a", "", "Open the call simulator"); a.href = "/simulator";
      const li = el("li"); li.append(a); list.append(li);
      return;
    }
    const n = call.turns.length;
    $("trace-meta").textContent = `Call ${call.session_id} · ${call.channel} · ${n} understood turn${n === 1 ? "" : "s"} · reply language ${LANG[call.language] || call.language}`;
    for (const t of call.turns) {
      const li = el("li");
      li.append(el("div", "heard", t.transcript ? `“${t.transcript}”` : "(no words)"));
      const dl = el("dl");
      row(dl, "Heard by", t.engine);
      const intents = (t.intents && t.intents.length > 1 ? t.intents : [t.intent]).filter(Boolean).map(INTENT);
      let intentText = intents.length ? intents.join(" + ") : (t.yes ? "yes" : t.no ? "no" : "not sure");
      if (t.confidence !== null && t.confidence !== undefined) intentText += ` · confidence ${Math.round(t.confidence * 100)}%`;
      row(dl, "Understood", intentText);
      row(dl, "Decided by", t.source === "language model fallback" ? "language model fallback (closed list of tasks)" : t.source);
      row(dl, "Details", slotsText(t.slots));
      row(dl, "Data read", t.data);
      row(dl, "Rule", t.rule);
      if (t.level !== null && t.level !== undefined) row(dl, "Shop level", `Level ${t.level}`);
      row(dl, "Reply", t.reply);
      row(dl, "Saved / sent", (t.actions || []).map(INTENT));
      let timing = `${t.ms} ms on the server`;
      if (t.fallback_ms !== null && t.fallback_ms !== undefined) timing += ` (fallback ${t.fallback_ms} ms)`;
      row(dl, "Timing", timing);
      li.append(dl); list.append(li);
    }
  }

  function ladder(title, steps) {
    const card = el("div", "card ladder");
    card.append(el("h3", "", title));
    const ol = el("ol");
    let activeSet = false;
    for (const [name, state, note] of steps) {
      const li = el("li");
      const step = el("span", "step", name);
      if (state) step.append(badge(state));
      if (!activeSet && (state === "live" || state === "on" || state === "always")) { step.classList.add("active"); activeSet = true; }
      if (state === "always") step.lastChild.remove();
      if (note) step.title = note;
      li.append(step); ol.append(li);
    }
    card.append(ol);
    return card;
  }

  function renderLadders(st) {
    const by = Object.fromEntries((st.services || []).map((s) => [s.service, s]));
    const s = (k) => (by[k] ? by[k].state : "off");
    const llm = st.language_model_fallback || { state: "off" };
    const box = $("ladders"); box.innerHTML = "";
    box.append(
      ladder("Hearing the caller", [
        ["Wispr Flow", s("speech_to_text")],
        ["Sarvam speech", s("speech_to_text_backup")],
        ["Browser speech or keypad", "always"],
        ["Polite end with a text summary", null],
      ]),
      ladder("Understanding the words", [
        ["State-pack rules", "always"],
        ["Language model (closed list)", llm.state === "live" ? "live" : llm.state],
        ["Ask again with two examples", null],
      ]),
      ladder("Speaking the reply", [
        ["Sarvam Bulbul voice", s("reply_voice")],
        ["Browser voice / Twilio Say", "always"],
      ]),
      ladder("Sending messages", [
        ["Twilio SMS / WhatsApp", s("sms") === "live" || s("whatsapp") === "live" ? "live" : s("sms")],
        ["Outbox (shown on the page)", "always"],
      ]),
      ladder("Knowing the shop", [
        ["State data", s("state_data") === "off" ? "off" : s("state_data")],
        ["Dealer updates", "always"],
        ["Cardholder reports", null],
        ["Public sales data", s("public_pds") === "off" ? null : s("public_pds")],
      ]),
    );
  }

  function renderRules(rules) {
    const dl = $("rules"); dl.innerHTML = "";
    for (const r of rules) dl.append(el("dt", "", r.name), el("dd", "", r.text));
  }

  function renderSources(src) {
    const tb = $("sources"); tb.innerHTML = "";
    for (const s of src) {
      const tr = el("tr");
      const th = el("th", "", s.name); th.scope = "row";
      th.append(el("div", "small", s.detail));
      tr.append(th, el("td", "", s.levels), el("td", "", s.freshness));
      tb.append(tr);
    }
  }

  function kpi(value, label, note, ok) {
    const div = el("div", "card kpi");
    div.append(el("div", "value", value), el("div", "label", label));
    const t = el("div", "target", note || "");
    if (ok !== undefined) t.className = "target " + (ok ? "good" : "short");
    div.append(t);
    return div;
  }

  function renderNumbers(n) {
    const box = $("numbers"); box.innerHTML = "";
    if (!n) { $("numbers-note").textContent = "Numbers not generated yet (run make numbers)."; return; }
    $("numbers-note").textContent = `Computed by make numbers on ${n.generated_at}: tests run, corpus scored, load-test log read. Never typed by hand.`;
    const u = n.unit_tests || {}, e = n.browser_tests || {}, o = n.offscript || {}, l = n.loadtest;
    const langs = Object.entries(o.by_language || {}).map(([k, v]) => `${LANG[k] || k} ${pct(v)}`).join(" · ");
    box.append(
      kpi(`${u.passed ?? "–"}`, "unit tests passing", u.failed ? `${u.failed} failing` : "0 failing", !u.failed),
      kpi(`${e.passed ?? "–"}`, "browser tests passing (Playwright + axe)", e.failed ? `${e.failed} failing` : "0 failing", !e.failed),
      kpi(`${n.acceptance_checks}`, "acceptance checks, each with an automated test", "see docs/ACCEPTANCE.md"),
      kpi(pct(o.accuracy), `off-script accuracy, rules only (${o.in_scope} of ${o.utterances} utterances in scope)`, langs),
      kpi(pct(o.heldout_accuracy), `held-out accuracy (${o.heldout} utterances never used for tuning)`, "target 90%", o.heldout_accuracy >= 0.9),
      kpi(`${o.wrong_actions}`, "wrong actions on the whole corpus", "target 0; every action still needs a spoken yes", o.wrong_actions === 0),
      kpi(o.with_fallback ? pct(o.with_fallback.accuracy) : "not run", "accuracy with the language-model fallback",
          o.with_fallback ? `held-out ${pct(o.with_fallback.heldout_accuracy)} · wrong actions ${o.with_fallback.wrong_actions}` : `no key in the build session · ${n.paid_requests} paid requests`),
      kpi(l ? `${l.p95_ms} ms` : "–", l ? `load-test p95 reply, 30 callers, ${l.requests} requests` : "load test", l ? `${l.errors} errors · target under 800 ms` : "", l ? l.target_met : undefined),
    );
  }

  async function load() {
    try {
      const [d, st] = await Promise.all([
        fetch("/api/how-it-decides").then((r) => r.json()),
        fetch("/api/status").then((r) => r.json()),
      ]);
      renderTrace(d.last_call); renderRules(d.rules); renderSources(d.sources); renderNumbers(d.numbers);
      renderLadders(st);
    } catch (err) {
      $("trace-meta").textContent = "Could not load. Check the connection and press Refresh.";
    }
  }

  $("refresh").addEventListener("click", load);
  load();
})();
