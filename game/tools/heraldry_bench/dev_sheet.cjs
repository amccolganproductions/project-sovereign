// Heraldry bench, the drawing desk: chosen charges at 300 px over a 10-unit
// grid (their raw 100-box), beside the shield at 120/34/18 px and the seals.
// Run after build.cjs:  node dev_sheet.cjs lion_rampant,bear,...  -> dev.png
// Playwright from the MAIN checkout's node_modules (SOVEREIGN_MAIN_NODE_MODULES).
const fs = require('fs');
const path = require('path');
const NM = process.env.SOVEREIGN_MAIN_NODE_MODULES ||
  'C:/Users/afoot/Documents/Project Sovereign/game/node_modules';
const { chromium } = require(path.join(NM, 'playwright'));
const OUT = path.resolve(__dirname, '../../test/out/heraldry-bench');
const lib = fs.readFileSync(path.join(OUT, 'heraldry.js'), 'utf8');
// "-" for no charge rows (PowerShell drops an empty argument)
const kinds = (process.argv[2] || '').split(',').filter((k) => k && k !== '-');
const extra = process.argv[3] ? JSON.parse(fs.readFileSync(process.argv[3], 'utf8')) : [];
const html = `<!doctype html><meta charset="utf-8"><style>
body{background:#1c1713;color:#ece2cc;font:12px Georgia;margin:10px}
.row{display:flex;gap:14px;align-items:center;margin-bottom:10px;background:#2a221c;padding:8px;border-radius:6px}
.raw{background:#e9dcc0}
</style><body><script>${lib}</script><script>
const H = window.Heraldry;
const grid = () => { let g = ''; for (let i = 0; i <= 100; i += 10) g +=
  '<path d="M'+i+' 0 V100 M0 '+i+' H100" stroke="#b9a" stroke-width="'+(i%50?0.2:0.5)+'"/>'; return g; };
const rows = ${JSON.stringify(kinds)}.map((k, i) => ({k, spec: {v:1, field:{div:'plain', t:['argent']},
  ordinary:null, charge:{kind:k, t:['gules','azure','vert','sable'][i%4], n:1, arr:'centre'}, diff:null}}))
  .concat(${JSON.stringify(extra)}.map((s) => ({k: s.name || '', spec: s.arms || s})));
for (const r of rows) {
  const raw = H.CHARGES[r.k]
    ? '<span class="raw">' + H.chargeSvg(r.k, r.spec.charge.t, 300, grid()) + '</span>' : '';
  document.body.insertAdjacentHTML('beforeend', '<div class="row">' + raw +
    H.shieldSvg(r.spec, 160) + H.shieldSvg(r.spec, 34) + H.shieldSvg(r.spec, 18) +
    H.sealSvg(r.spec, {px: 120, legend: 'SIGILLVM ' + r.k}) + H.sealSvg(r.spec, {px: 40}) +
    H.sealSvg(r.spec, {px: 100, shape: 'vesica', wax: 'green'}) + '<b>' + r.k + '</b></div>');
}
</script>`;
fs.writeFileSync(path.join(OUT, 'dev.html'), html);
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1100, height: 600 } });
  const errs = [];
  p.on('pageerror', (e) => errs.push(String(e)));
  await p.goto('file:///' + path.join(OUT, 'dev.html').replace(/\\/g, '/'));
  await p.screenshot({ path: path.join(OUT, 'dev.png'), fullPage: true });
  console.log('dev.png', errs.length ? errs : 'no errors');
  await b.close();
})();
