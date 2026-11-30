// Coverage: what the search sees and what it may miss (/api/coverage, core/coverage.py), in six cards.
document.addEventListener("alpine:init", () => {
  Alpine.data("coverage", () => ({
    r: null, err: "", loading: true,
    async init() {
      this.loading = true; this.err = "";
      try { this.r = await api("/api/coverage"); } catch (e) { this.err = e.message; }
      this.loading = false;
    },
    pct(x) { return x == null ? "–" : Math.round(x * 100) + "%"; },
    n(x) { return x == null ? "–" : Math.round(x).toLocaleString(); },
    broken(s) { return (s.health?.streak || 0) >= 3; },
    cutOff() { return Object.entries(this.r.queries).flatMap(([b, v]) => v.cut_off.map(c => ({ board: b, ...c }))); },
    never() { return Object.values(this.r.queries).reduce((a, v) => a + v.never.length, 0); },
    noSite() { return this.r.employers.preferred.filter(p => !p.site || p.off || p.error); },
    audit() { return this.r.hidden.audit; },
    missHigh() { const m = this.audit().miss_share; return m != null && m > 0.05; },
  }));
});
