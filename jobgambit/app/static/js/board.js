// Board: the search, postings in sections by job type, filters, and adding a posting by hand. Settings: search parts.
const SECTION_OF = { part_time: "full_time", graduate: "full_time", freelance: "full_time" };
const STATUS_SECTION = { applying: "applying", starred: "shortlisted" };
window.personalSections = () => ["applying", "starred"];  // the Board's sections of the person's own lists
const MOVES = { shortlisted: "board.starred_one" };  // ⭐: the posting leaves its job-type list for Starred (a toast, Undo)

document.addEventListener("alpine:init", () => {
  Alpine.data("board", () => ({
    jobs: [], less: null, lessTotal: 0, lessCounts: {}, lessCountries: [], lessTimer: null,
    status: { running: false, log: [], summary: "", health: {} }, section: "full_time", country: "", sort: "fit",
    q: "", days: "", reason: "", limit: 100, url: "", text: "", busy: "", err: "", addErr: "", adding: false, loading: true, poll: null,
    async init() {
      this.country = Alpine.store("app").state?.preferences.targets?.[0]?.code || "";  // the first target country, not all
      this.section = this.sections()[0];  // the kind of job they picked first
      // where they were: kept for this tab's session, also across a reload (per viewer; storage may be off)
      try { Object.assign(this, JSON.parse(sessionStorage.getItem("board") || "null") || {}); } catch {}
      if (Alpine.store("app").boardState) Object.assign(this, Alpine.store("app").boardState);
      await this.load();
      if (this.section === "less") await this.loadLess();
      for (const k of ["q", "days", "sort", "country", "reason"])  // Less relevant is filtered on the server: a change loads it again
        this.$watch(k, () => { if (this.section !== "less") return; clearTimeout(this.lessTimer); this.lessTimer = setTimeout(() => this.loadLess(), k === "q" ? 300 : 0); });
      await this.watch();
      let saved = 0;
      try { saved = +sessionStorage.getItem("board-scroll") || 0; } catch {}
      requestAnimationFrame(() => scrollTo(0, Alpine.store("app").scrolls["board/"] || saved));
      this.onHide = () => this.remember();
      addEventListener("pagehide", this.onHide);
    },
    destroy() {
      clearTimeout(this.poll);
      this.remember();
      removeEventListener("pagehide", this.onHide);
    },
    remember() {
      const state = Object.fromEntries(["section", "country", "sort", "q", "days", "reason", "limit"].map(k => [k, this[k]]));
      Alpine.store("app").boardState = state;
      try { sessionStorage.setItem("board", JSON.stringify(state)); sessionStorage.setItem("board-scroll", String(scrollY)); } catch {}
    },
    async load() {  // the open postings; Less relevant loads on first visit
      this.err = "";
      try { this.jobs = await api("/api/board?show=open"); if (this.less) await this.loadLess(); }
      catch (e) { this.err = t("board.load_failed") + " " + e.message; }
      this.loading = false;
    },
    reload() { this.loading = true; this.load(); },
    async loadLess(more = false) {  // one page of 100 from the server, filtered and sorted there; More adds the next
      const p = new URLSearchParams({ show: "filtered", reason: this.reason, q: this.q, country: this.country, days: this.days || 0,
                                      sort: this.sort, offset: more ? this.less.length : 0 });
      this.err = "";
      try {
        const page = await api("/api/board?" + p);
        this.less = more ? [...this.less, ...page.rows] : page.rows;
        this.lessTotal = page.total;
        if (page.counts) { this.lessCounts = page.counts; this.lessCountries = page.countries; }
      } catch (e) { this.err = t("board.load_failed") + " " + e.message; }
    },
    async pick(s) {
      this.section = s; this.limit = 100;
      if (s !== "less") return;
      if (!this.less) { this.sort = "new"; this.loading = true; }
      await this.loadLess();  // one page: the filters may have changed in another section meanwhile
      this.loading = false;
    },
    sections() {
      const types = Alpine.store("app").state?.preferences.job_types || ["full_time"];
      return [...new Set(types.map(x => SECTION_OF[x] || x))];
    },
    sectionOf(j) { const s = SECTION_OF[j.type] || j.type || "full_time"; return this.sections().includes(s) ? s : this.sections()[0]; },
    byStatus(s) { return STATUS_SECTION[s] !== undefined; },  // ⭐ / ⚡: every job type in one list
    inSection(j, s) { return this.byStatus(s) ? j.status === STATUS_SECTION[s] : this.sectionOf(j) === s && !MOVES[j.status]; },
    inCountry(j) { return !this.country || !j.country || j.country === this.country; },  // no known country: shown everywhere;
    // the person's own lists (In progress, Starred…): the country filter never hides them
    count(s) { return s === "less" ? (this.less ? Object.values(this.lessCounts).reduce((a, b) => a + b, 0) : this.country ? null : Alpine.store("app").n.less ?? 0)
                                   : this.jobs.filter(j => this.inSection(j, s) && (this.byStatus(s) || this.inCountry(j))).length; },
    reasonCount(r) { return r ? this.lessCounts[r] || 0 : Object.values(this.lessCounts).reduce((a, b) => a + b, 0); },
    rows() { return this.section === "less" ? this.less || [] : this.jobs.filter(j => this.inSection(j, this.section)); },
    countries() { return [...new Set([this.country, ...(this.section === "less" ? this.lessCountries : this.rows().map(j => j.country))].filter(Boolean))]; },
    countryName(c) { try { return new Intl.DisplayNames([document.documentElement.lang], { type: "region" }).of(c); } catch { return c; } },
    matching() {
      if (this.section === "less") return this.less || [];  // filtered on the server
      const q = this.q.toLowerCase(), since = this.days && new Date(Date.now() - this.days * 864e5).toISOString().slice(0, 10);
      return this.rows().filter(j => (this.byStatus(this.section) || this.inCountry(j)) && (this.section !== "less" || !this.reason || j.reason === this.reason)
        && (!since || (j.posted || j.first_seen || "").slice(0, 10) >= since)
        && (!q || `${j.title} ${j.company} ${j.location}`.toLowerCase().includes(q)));
    },
    visible() {
      const by = { fit: (a, b) => (b.score || 0) - (a.score || 0),
                   new: (a, b) => (b.posted || b.first_seen || "").localeCompare(a.posted || a.first_seen || ""),
                   deadline: (a, b) => (a.deadline || "9999").localeCompare(b.deadline || "9999") }[this.sort];
      if (this.section === "less") return this.less || [];  // sorted on the server, in pages
      return this.matching().sort(by).slice(0, this.limit);
    },
    left() { return this.section === "less" ? this.lessTotal - (this.less || []).length : this.matching().length - this.limit; },
    more() { if (this.section === "less") this.loadLess(true); else this.limit += 100; },
    emptyText() {
      if (this.rows().length) return t("board.empty_filter");
      return t(this.section === "less" ? "board.empty_less" : "board.empty");
    },
    statusLine() {
      if (this.status.running) return this.status.log.at(-1) || t("board.searching");
      if (this.status.summary) return this.status.summary + ".";
      const h = Object.values(this.status.health || {}), last = h.map(x => x.last || "").sort().at(-1), bad = h.filter(x => x.error).length;
      if (!last) return t("board.never");
      return t("board.last", { when: last === new Date().toISOString().slice(0, 10) ? t("board.today") : fmtDate(last) })
        + (bad ? " · " + t("board.problems", { n: bad }) : "") + ".";
    },
    band(s) {  // score.BANDS, from /api/state
      const b = Alpine.store("app").state?.bands || { strong: 50, good: 35, possible: 25 };
      return s >= b.strong ? "strong" : s >= b.good ? "good" : s >= b.possible ? "possible" : "long";
    },
    meta(j) {
      const when = j.posted ? t("board.posted", { d: fmtDate(j.posted.slice(0, 10)) }) : t("board.seen", { d: fmtDate(j.first_seen) });
      return [j.company, j.location, j.source + (j.site_url ? " · " + t("board.also_site") : ""), when].filter(Boolean).join(" · ");
    },
    parts(j) { return (j.why || "").split(" · ").filter(Boolean); },
    warns(j) { return this.parts(j).filter(p => p.startsWith("⚠")); },
    whyText(j) { return this.parts(j).filter(p => !p.startsWith("⚠")).join(" · "); },
    closes(d) {
      const n = Math.ceil((new Date(d) - new Date(new Date().toISOString().slice(0, 10))) / 864e5);
      return n <= 0 ? t("board.closes_today") : t("board.closes_in", { n });
    },
    async search() { await api("/api/search/run", { method: "POST" }); this.watch(); },
    async watch() {
      clearTimeout(this.poll);
      this.status = await api("/api/search/status");
      if (this.status.running) this.poll = setTimeout(() => this.watch(), 2000);
      else if (this.status.summary) this.load();
    },
    async rank() {
      this.busy = t("board.ranking"); this.err = "";
      try { await api("/api/search/rank", { method: "POST" }); await this.load(); } catch (e) { this.err = e.message; }
      this.busy = "";
    },
    async add() {
      this.adding = true; this.addErr = "";
      try { this.open((await api("/api/jobs/intake", { json: { url: this.url, text: this.text } })).key); }
      catch (e) { this.addErr = e.message; }
      this.adding = false;
    },
    open(key) { Alpine.store("app").applyKey = key; Alpine.store("app").show("apply"); },
    async setStatus(j, status) {
      try { await api(`/api/jobs/${j.key}/status`, { method: "PUT", json: { status } }); }
      catch (e) { return Alpine.store("toast").show(e.message, "bad"); }
      j.status = status;
      if (status === "skipped") {  // gone from the board at once, with a few seconds to take it back
        this.jobs = this.jobs.filter(x => x !== j);
        const why = r => api(`/api/jobs/${j.key}/status`, { method: "PUT", json: { status: "skipped", reason: r } })
          .then(() => Alpine.store("toast").show(t("board.skip_thanks"))).catch(e => Alpine.store("toast").show(e.message, "bad"));
        Alpine.store("toast").show(t("board.skipped"), "ok", async () => { await this.setStatus(j, "new"); if (j.status === "new") this.jobs.push(j); },
          ["senior", "language", "field", "place", "company", "other"].map(r => ({ label: t("board.skip_why." + r), run: () => why(r) })));
      } else if (MOVES[status] && !this.byStatus(this.section) && this.section !== "less") {  // Less relevant: keep() says it
        Alpine.store("toast").show(t(MOVES[status]), "ok", () => this.setStatus(j, "new"));
      }
      Alpine.store("app").counts();
    },
    async saveNote(j) {
      try { await api(`/api/jobs/${j.key}/note`, { method: "PUT", json: { note: j.note || "" } }); Alpine.store("saved").ping(); }
      catch (e) { Alpine.store("toast").show(e.message, "bad"); }
    },
    async discard(j) {  // the draft is thrown away; the job stays on the board as new
      if (!confirm(t("board.discard_confirm"))) return;
      try { await api(`/api/apply/${j.key}`, { method: "DELETE" }); }
      catch (e) { return Alpine.store("toast").show(e.message, "bad"); }
      j.status = "new";
      Alpine.store("toast").show(t("board.discarded"));
      Alpine.store("app").counts();
    },
    async keep(j, status = "new") {  // Less relevant -> the board, for good (also ⚡ and Apply)
      await this.setStatus(j, status);
      if (j.status !== status) return false;
      this.less = this.less.filter(x => x !== j);
      this.lessTotal--;
      if (this.lessCounts[j.reason]) this.lessCounts[j.reason]--;
      this.jobs.push({ ...j, reason: "" });
      Alpine.store("toast").show(t(status === "new" ? "board.moved" : "board.queued_one"));
      return true;
    },
    async applyLess(j) { if (await this.keep(j)) this.open(j.key); },
    soon(d) { return d && (new Date(d) - new Date()) / 864e5 < 7; },
  }));

  // Board: 10 hidden postings a day to label (/api/audit). The labels measure what the filter hides (core/audit.py).
  Alpine.data("audit", () => ({
    rows: [], report: null,
    async init() {
      try { this.rows = await api("/api/audit"); if (this.rows.length && !this.left()) this.report = await api("/api/audit/report"); } catch {}
    },
    left() { return this.rows.filter(r => !r.label).length; },
    meta(r) { return [r.company, r.location, r.source].filter(Boolean).join(" · "); },
    why(r) { return (r.why || "").replace(/^\[\w+\]\s*/, ""); },
    async set(r, label) {
      try { await api(`/api/audit/${r.key}`, { method: "PUT", json: { label } }); }
      catch (e) { return Alpine.store("toast").show(e.message, "bad"); }
      r.label = label;
      if (label === "good") { this.$dispatch("audit-good"); Alpine.store("app").counts(); }
      if (!this.left()) this.report = await api("/api/audit/report").catch(() => null);
    },
    doneText() {
      const r = this.report;
      if (!r || r.not_measured.length === Object.keys(r.groups).length) return t("audit.thanks");
      return t("audit.done", { n: Math.round(r.hidden), a: Math.round(r.hidden_low), b: Math.round(r.hidden_high) });
    },
  }));

  Alpine.data("sites", () => ({  // Settings → Career sites (parts/sites.html)
    rows: [], summary: null, q: "", limit: 50, url: "", name: "", adding: false, err: "",
    async init() { await this.load(); },
    async load() {
      try { ({ rows: this.rows, summary: this.summary } = await api("/api/sites")); } catch (e) { this.err = e.message; }
    },
    matching() {
      const q = this.q.toLowerCase();
      return this.rows.filter(s => !q || `${s.company} ${s.kind} ${s.ref}`.toLowerCase().includes(q));
    },
    summaryText() {
      if (!this.summary) return "";
      const how = Object.entries(this.summary.origins).map(([o, n]) => `${n} ${t("sites.origin." + o)}`).join(" · ");
      return t("sites.summary", { on: this.summary.on, total: this.summary.total }) + (how ? " · " + how : "");
    },
    lastScan(s) {
      if (!s.last_scan) return t("sites.not_yet");
      if (s.error) return (s.fails >= 3 ? t("sites.paused") + " · " : "") + s.error;
      if (s.empty_since) return t("sites.empty_for", { n: s.zeros }) + " · " + fmtDate(s.last_scan);
      return t("sites.jobs", { n: s.last_count }) + " · " + fmtDate(s.last_scan);
    },
    async toggle(s) {
      const off = !s.off;
      try { await api("/api/sites", { method: "PUT", json: { kind: s.kind, ref: s.ref, off } }); s.off = off; Alpine.store("toast").show(t("saved")); }
      catch (e) { Alpine.store("toast").show(e.message, "bad"); }
    },
    async add() {
      this.adding = true; this.err = "";
      try { await api("/api/sites", { json: { url: this.url, name: this.name } }); this.url = this.name = ""; await this.load();
            Alpine.store("toast").show(t("sites.added")); }
      catch (e) { this.err = e.message; }
      this.adding = false;
    },
  }));
});
