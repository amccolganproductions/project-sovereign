// Heraldry bench, step 2: inline the built module and the exported arms into
// template.html -> game/test/out/heraldry-bench/heraldry-bench.html (the page
// published as the "Heraldry Bench" artifact; its notes live in its `notes` db).
const fs = require('fs');
const path = require('path');
const OUT = path.resolve(__dirname, '../../test/out/heraldry-bench');
const lib = fs.readFileSync(path.join(OUT, 'heraldry.js'), 'utf8');
const data = fs.readFileSync(path.join(OUT, 'arms.json'), 'utf8');
const page = fs.readFileSync(path.join(__dirname, 'template.html'), 'utf8')
  .replace('/*__LIB__*/', () => lib)
  .replace('/*__DATA__*/', () => data);
fs.writeFileSync(path.join(OUT, 'heraldry-bench.html'), page);
console.log('page', path.join(OUT, 'heraldry-bench.html'), page.length, 'bytes');
