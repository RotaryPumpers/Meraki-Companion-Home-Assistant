'use strict';
const $ = id => document.getElementById(id);
const SVG = 'http://www.w3.org/2000/svg';
const still = matchMedia('(prefers-reduced-motion: reduce)');
let state = {samples: [], live: {}}, online = false, busy = false, view = 'live';
let shots = [], catalog = {recipes: [], bags: [], selected: null}, care = null;
let current = null, shown = null, shotLimit = 30, stamp = '', connection = null;
let draft = null, draftPhoto = '';

// Small helpers -------------------------------------------------------------
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === 'class') node.className = value;
    else if (key.startsWith('aria') || key.startsWith('data')) node.setAttribute(key.replace(/[A-Z]/g, c => '-' + c.toLowerCase()), value);
    else node[key] = value;
  }
  node.append(...children.filter(c => c != null && c !== '' && c !== false));
  return node;
}
const num = (value, unit = '', digits = 1) => Number.isFinite(value) ? value.toFixed(digits) + unit : '—';
const plain = value => Number.isFinite(value) ? String(Math.round(value * 10) / 10) : '—';
const range = (low, high, unit) => Number.isFinite(low) ? plain(low) + (high > low ? '–' + plain(high) : '') + unit : '—';
const many = (n, one) => n + ' ' + one + (n === 1 ? '' : 's');
const when = utc => new Date(utc).toLocaleString([], {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'});
const longDay = utc => new Date(utc).toLocaleDateString([], {month: 'short', day: 'numeric', year: 'numeric'});
const dayOf = iso => { const [y, m, d] = iso.split('-').map(Number); return new Date(y, m - 1, d); };
const daysSince = iso => Math.round((new Date().setHours(0, 0, 0, 0) - dayOf(iso)) / 864e5);
// Whole calendar days, so something done last night reads as yesterday.
const daysAgo = utc => Math.round((new Date().setHours(0, 0, 0, 0) - new Date(utc).setHours(0, 0, 0, 0)) / 864e5);
const ago = utc => { const d = daysAgo(utc); return d < 1 ? 'today' : d === 1 ? 'yesterday' : d + ' days ago'; };
let fade;
function message(text, good = false) {
  const m = $('message'); clearTimeout(fade);
  m.textContent = text; m.hidden = !text; m.classList.toggle('good', good);
  if (good) fade = setTimeout(() => message(''), 8000);
}
// AbortSignal.timeout is unavailable on iOS 15 (including iPhone 6s).
// Keep the deadline active through response-body parsing, then always clear it.
async function request(path, options, timeout, consume) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try { return await consume(await fetch('./' + path, {...options, signal: controller.signal})); }
  finally { clearTimeout(timer); }
}
async function read(path) {
  return request(path, {cache: 'no-store'}, 15000, response => {
    if (!response.ok) throw Error('Could not load your saved data.');
    return response.json();
  });
}
async function send(name, body, timeout = 15000) {
  const raw = body === undefined || body instanceof Blob;
  return request(name, {method: 'POST', headers: {'X-Meraki-Action': name}, body: raw ? body : JSON.stringify(body)}, timeout, async response => {
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw Error(data.error || 'That could not be done right now.');
    return data;
  });
}
async function upload(file, progress) {
  const size = 2 * 1024 * 1024, parts = Math.max(1, Math.ceil(file.size / size));
  for (let i = 0; i < parts; i++) { progress(Math.round(i / parts * 100)); await send('import-part?part=' + i, file.slice(i * size, (i + 1) * size), 60000); }
}
async function act(name, body, done = '') {
  if (busy) return false;
  busy = true; render();
  try { await send(name, body); message(done, true); return true; }
  catch (error) { message(error.message); return false; }
  finally { busy = false; render(); }
}
function show(name) {
  view = name;
  for (const section of document.querySelectorAll('.view')) section.hidden = section.id !== name;
  const tab = {editor: 'recipes', detail: 'shots', comparison: 'shots'}[name] || name;
  for (const button of document.querySelectorAll('header [data-view]')) button.classList.toggle('active', button.dataset.view === tab);
  $('title').textContent = {live: 'Record', shots: 'Your shots', recipes: 'Recipes', editor: 'Recipe', comparison: 'Compare', care: 'Care', settings: 'Settings'}[name] || '';
  message(''); scrollTo(0, 0);
  if (name === 'care') loadCare(); else render();
  if (name === 'shots') drawDialing();
}
document.querySelectorAll('[data-view]').forEach(b => b.onclick = () => show(b.dataset.view));
function stats(parent, items) {
  // Only what changed is touched, so numbers do not flicker.
  const rows = items.filter(Boolean);
  if (parent.children.length !== rows.length) parent.replaceChildren(...rows.map(() => el('div', {class: 'stat'}, el('span'), el('strong'))));
  rows.forEach(([name, value, color], i) => {
    const box = parent.children[i], label = box.firstChild;
    if (label.textContent !== name) { label.replaceChildren(color ? el('em') : '', name); if (color) box.style.setProperty('--c', color); }
    if (box.lastChild.textContent !== value) box.lastChild.textContent = value;
  });
}

// Bag photos ------------------------------------------------------------------
function bagArt(seed) {
  const tones = [['#7a3b22', '#f0d9b8', '#d9cdbb'], ['#23566b', '#f3e7c9', '#c5d3d4'], ['#4b4168', '#e9dff0', '#d2cbd9'], ['#2f5d46', '#e6efdc', '#c9d6ca']];
  let hash = 0; for (const c of seed || 'x') hash = (hash * 31 + c.charCodeAt(0)) >>> 0;
  const [bag, label, back] = tones[hash % tones.length];
  const box = el('div');
  // Fixed drawing with fixed colors: nothing typed by a person reaches this markup.
  box.innerHTML = `<svg viewBox="0 0 240 300" preserveAspectRatio="xMidYMid slice" aria-hidden="true"><rect width="240" height="300" fill="${back}"/><path d="M58 62l8-10h108l8 10-4 22 6 172q0 6-6 6H62q-6 0-6-6l6-172z" fill="${bag}"/><path d="M58 62h124l-4 20H62z" opacity=".2"/><rect x="78" y="126" width="84" height="84" rx="4" fill="${label}"/><path d="M120 140c14 0 18 12 18 22s-6 24-18 24-18-14-18-24 4-22 18-22z" fill="${bag}"/><path d="M122 141q-10 20 0 44" stroke="${label}" stroke-width="3" fill="none"/></svg>`;
  return box.firstChild;
}
function photo(recipe) {
  const box = el('div', {class: 'photo'});
  if (recipe?.record_photo) {
    const image = el('img', {src: './photos/' + recipe.record_photo, alt: 'Photo of the ' + recipe.name + ' bag', loading: 'lazy'});
    image.onerror = () => image.replaceWith(bagArt(recipe.id));
    box.append(image);
  } else box.append(bagArt(recipe?.id));
  return box;
}
const bagOf = recipe => catalog.bags.find(b => b.id === recipe?.bag_id);
const beanName = bag => bag ? [bag.brand, bag.name].filter(Boolean).join(' · ') : '';
function bagAge(bag) {
  if (bag?.age_days == null) return beanName(bag);
  return beanName(bag) + ' · ' + many(bag.age_days, 'day') + (bag.age_basis === 'opened' ? ' since opening' : ' since roast');
}

// Charts ------------------------------------------------------------------------
const COPPER = '#b0591a', GREEN = '#2a7049', SLATE = '#56636b', BAND = '#b4d6c2';
const FONT = '12px "Space Grotesk", system-ui';
function chart(id, lines, {target = null, unit = '', low = 0, floor = 10, step = 10, seconds = 10, times = true, win = null, empty = ''} = {}) {
  const canvas = $(id), width = canvas.clientWidth, height = canvas.clientHeight;
  if (width < 80) return;
  const dpr = devicePixelRatio || 1;
  canvas.width = width * dpr; canvas.height = height * dpr;
  const ctx = canvas.getContext('2d'); ctx.scale(dpr, dpr);
  const points = lines.flatMap(l => l.rows.filter(r => Number.isFinite(r[1])));
  const end = Math.max(seconds, ...points.map(r => r[0]));
  const high = Math.max(floor, Math.ceil(Math.max(target || 0, ...points.map(r => r[1])) / step) * step);
  const left = 34, right = width - 6, top = 8, bottom = height - (times ? 22 : 6);
  const x = t => left + (right - left) * t / end, y = v => bottom - (bottom - top) * (Math.max(low, v) - low) / (high - low);
  if (win && win[0] < end) { ctx.fillStyle = BAND; ctx.globalAlpha = .55; ctx.fillRect(x(win[0]), top, x(Math.min(end, win[1])) - x(win[0]), bottom - top); ctx.globalAlpha = 1; }
  ctx.font = FONT; ctx.strokeStyle = '#e2e8e3'; ctx.textAlign = 'right';
  const ticks = height < 100 ? 2 : 3;
  for (let i = 0; i < ticks; i++) {
    const value = low + (high - low) * i / (ticks - 1);
    ctx.fillStyle = '#56635b'; ctx.fillText(Math.round(value) + unit, left - 7, y(value) + 4);
    ctx.beginPath(); ctx.moveTo(left, y(value)); ctx.lineTo(right, y(value)); ctx.stroke();
  }
  const every = [2, 5, 10, 20, 30, 60, 120].find(s => end / s <= 5) || 300;
  for (let t = 0; times && t <= end; t += every) { ctx.textAlign = !t ? 'left' : x(t) > right - 14 ? 'right' : 'center'; ctx.fillText(t + ' s', x(t), height - 5); }
  if (target) { ctx.strokeStyle = GREEN; ctx.lineWidth = 1.5; ctx.setLineDash([5, 5]); ctx.beginPath(); ctx.moveTo(left, y(target)); ctx.lineTo(right, y(target)); ctx.stroke(); ctx.setLineDash([]); }
  ctx.lineJoin = ctx.lineCap = 'round';
  for (const line of lines) {
    const path = new Path2D(); let previous = null, start = null, run = new Path2D();
    const fill = () => {
      if (!line.fill || !start || previous === start) return;
      const area = new Path2D(run); area.lineTo(x(previous[0]), bottom); area.lineTo(x(start[0]), bottom); area.closePath();
      ctx.globalAlpha = .16; ctx.fillStyle = line.color; ctx.fill(area); ctx.globalAlpha = 1;
    };
    for (const row of line.rows) {
      if (!Number.isFinite(row[1])) { fill(); previous = start = null; continue; }
      if (!previous || row.gap || (line.gap && row[0] - previous[0] > line.gap)) {
        fill(); start = row; run = new Path2D(); run.moveTo(x(row[0]), y(row[1])); path.moveTo(x(row[0]), y(row[1]));
      } else { run.lineTo(x(row[0]), y(row[1])); path.lineTo(x(row[0]), y(row[1])); }
      previous = row;
    }
    fill();
    ctx.strokeStyle = line.color; ctx.lineWidth = line.thin ? 2 : 3; ctx.setLineDash(line.dash || []); ctx.stroke(path); ctx.setLineDash([]);
    const last = line.dot && line.rows.findLast(r => Number.isFinite(r[1]));
    if (last) { ctx.fillStyle = line.color; ctx.beginPath(); ctx.arc(x(last[0]), y(last[1]), 4.5, 0, 7); ctx.fill(); }
  }
  if (!points.length && empty) { ctx.textAlign = 'center'; ctx.fillStyle = '#56635b'; ctx.fillText(empty, (left + right) / 2, (top + bottom) / 2 + 4); }
}
function flow(rows, live) {
  let from = 0; const parts = [];
  for (let i = 1; i <= rows.length; i++) {
    if (i < rows.length && rows[i][0] > rows[i - 1][0] && rows[i][0] - rows[i - 1][0] <= .85 && rows[i][1] >= rows[i - 1][1] - 2) continue;
    parts.push(rows.slice(from, i)); from = i;
  }
  return parts.flatMap(part => part.map(([time]) => {
    const near = part.filter(r => r[0] >= time - (live ? 5 : 2.5) && r[0] <= time + (live ? 0 : 2.5));
    if (near.length < 3 || near.at(-1)[0] - near[0][0] < 2) return [time, NaN];
    let sx = 0, sy = 0, sxx = 0, sxy = 0;
    for (const [t, w] of near) { const d = t - time; sx += d; sy += w; sxx += d * d; sxy += d * w; }
    const slope = (near.length * sxy - sx * sy) / (near.length * sxx - sx * sx);
    return [time, slope >= -.1 ? Math.max(0, slope) : NaN];
  }));
}
const weightLine = (rows, color = COPPER, more = {}) => ({rows: rows || [], color, gap: 3.5, fill: true, ...more});
const flowLine = (rows, more = {}) => ({rows, color: GREEN, fill: true, ...more});
const dashed = rows => ({rows: rows || [], color: '#56635b', dash: [3, 5], thin: true, gap: 3.5});
const flowOptions = {floor: 2, step: 1};
// A recipe's own time window, or nothing when it has none.
const windowOf = recipe => recipe && recipe.shot_time_window !== false && recipe.time_max_s > recipe.time_s ? [recipe.time_s, recipe.time_max_s] : null;
// A shot saved before its recipe had a window is judged by the recipe as it is now.
const judge = shot => windowOf(shot?.recipe) ? shot.recipe : windowOf(recipeOf(shot)) ? {...shot.recipe, ...(({time_s, time_max_s}) => ({time_s, time_max_s, shot_time_window: true}))(recipeOf(shot))} : shot?.recipe;
const aim = recipe => { const w = windowOf(recipe); return w ? 'aim ' + plain(w[0]) + '–' + plain(w[1]) + ' s' : 'brew time'; };
function timing(recipe, seconds) {
  const w = windowOf(recipe); if (!w || !(seconds >= 10)) return null; // Anything shorter was stopped by hand.
  const s = Math.round(seconds * 10) / 10;
  return s < w[0] ? {off: (w[0] - s).toFixed(1) + ' s fast', tip: 'Try one step finer.'} : s > w[1] ? {off: (s - w[1]).toFixed(1) + ' s slow', tip: 'Try one step coarser.'} : {off: '', tip: 'Keep this grind.'};
}
const favouriteOf = (recipe, not) => recipe && shots.find(s => s.favourite && s.id !== not && s.recipe?.id === recipe.id);

// The ring --------------------------------------------------------------------------
// Copper is weight toward the target. Green is time, and its pale part is the recipe's time window.
const R1 = 2 * Math.PI * 134, R2 = 2 * Math.PI * 114;
const clamp = v => Math.max(0, Math.min(1, v || 0));
const trace = rows => rows.map((p, i) => (i ? 'L' : 'M') + p[0].toFixed(1) + ' ' + p[1].toFixed(1)).join('');
const CUP = 'M86 142h88q0 58-29 67h-30q-29-9-29-67z', GLASS = 'M84 136h92l-8 72q-1 7-8 7h-60q-7 0-8-7z';
const cupHalf = y => 44 * Math.sqrt(Math.max(0, 1 - Math.pow(clamp((y - 142) / 67), 2.2) * .88));
function bowl(a, b) {
  const l = [], r = [];
  for (let i = 0; i <= 10; i++) { const y = a + (b - a) * i / 10; l.push([130 - cupHalf(y) + 1.5, y]); r.unshift([130 + cupHalf(y) - 1.5, y]); }
  return trace(l.concat(r)) + 'z';
}
class Ring {
  constructor(box, label) {
    box.innerHTML = `<svg viewBox="0 0 300 300" role="img" aria-label="${label}"><circle cx="150" cy="150" r="134" fill="none" stroke="#e3ebe5" stroke-width="15"/>
<g data-p="time"><circle cx="150" cy="150" r="114" fill="none" stroke="#e3ebe5" stroke-width="7"/><circle data-p="band" cx="150" cy="150" r="114" fill="none" stroke="${BAND}" stroke-width="13"/><circle data-p="inner" cx="150" cy="150" r="114" fill="none" stroke-width="7" stroke-linecap="round" transform="rotate(-90 150 150)"/></g>
<circle data-p="outer" cx="150" cy="150" r="134" fill="none" stroke="${COPPER}" stroke-width="15" stroke-linecap="round" transform="rotate(-90 150 150)"/>
<g data-p="heat" text-anchor="middle" font-family="Space Grotesk, sans-serif"><text data-p="count" x="150" y="156" font-size="76" font-weight="700" fill="#16201b" letter-spacing="-3"></text><text x="150" y="188" font-size="19" font-weight="500" fill="#56635b">seconds</text></g>
<g data-p="grind" transform="translate(38 36) scale(.86)"><path d="M101 36h58l-11 30h-36z" fill="#7d8f85"/><path d="M136 36h23l-11 30h-12z" fill="#4f6258"/><rect x="118" y="66" width="24" height="10" rx="2" fill="#4f6258"/><path data-p="dust" stroke="#8a5a36" stroke-width="4.4" stroke-linecap="round" fill="none"/><path d="${GLASS}" fill="#dfe7e2"/><path data-p="pile" fill="#6b4226"/><path d="${GLASS}" fill="none" stroke="#7d8f85" stroke-width="3.5"/><rect x="77" y="130" width="106" height="8" rx="4" fill="#7d8f85"/></g>
<g data-p="brew" transform="translate(38 36) scale(.86)"><rect x="36" y="53" width="58" height="12" rx="6" fill="#4f6258"/><rect x="82" y="30" width="96" height="18" rx="6" fill="#4f6258"/><path d="M90 48h80v20q0 7-7 7H97q-7 0-7-7z" fill="#7d8f85"/><path d="M145 48h25v20q0 7-7 7h-18z" fill="#4f6258" opacity=".5"/><ellipse cx="130" cy="75" rx="33" ry="4.5" fill="#3a2113"/><path data-p="cone" fill="#9a5622"/><path data-p="stream" fill="none" stroke="#9a5622" stroke-width="4.2" stroke-linecap="round"/><ellipse cx="130" cy="214" rx="60" ry="6" fill="#d8e1db"/><path d="M174 152q27-2 22 20t-34 18" fill="none" stroke="#a9b9af" stroke-width="7"/><path d="${CUP}" fill="#fbfaf7"/><path data-p="coffee" fill="#4a2713"/><path data-p="crema" fill="#d0924c"/><path d="${CUP}" fill="none" stroke="#a9b9af" stroke-width="3.5"/></g>
<g data-p="play"><circle cx="150" cy="150" r="46" fill="#24674a"/><path d="M137 127v46l38-23z" fill="#fff"/></g></svg>`;
    this.p = {}; for (const node of box.querySelectorAll('[data-p]')) this.p[node.dataset.p] = node;
  }
  arc(name, part, length) { this.p[name].setAttribute('stroke-dasharray', `${length * clamp(part)} ${length * 2}`); this.p[name].style.opacity = part > .004 ? 1 : 0; }
  // scene: heat, grind or brew. Every other value is a part of a whole, from 0 to 1.
  draw({scene, outer = 0, inner = null, color = GREEN, win = null, running = false, count = '', play = false}, now) {
    const p = this.p, move = running && !still.matches;
    for (const name of ['heat', 'grind', 'brew']) p[name].style.display = scene === name && !play ? '' : 'none';
    p.play.style.display = play ? '' : 'none'; p.time.style.display = inner === null ? 'none' : '';
    this.arc('outer', outer, R1); this.arc('inner', inner, R2); p.inner.setAttribute('stroke', color);
    p.band.style.display = win ? '' : 'none';
    if (win) { p.band.setAttribute('stroke-dasharray', `${R2 * (win[1] - win[0])} ${R2 * 2}`); p.band.setAttribute('transform', `rotate(${win[0] * 360 - 90} 150 150)`); }
    if (scene === 'heat') p.count.textContent = count;
    if (scene === 'grind') {
      const part = clamp(outer), top = 208 - 60 * part, t = now / 1000; let dust = '';
      if (move) for (let i = 0; i < 30; i++) { const q = (t * 1.9 + i / 30) % 1; dust += 'M' + (130 + ((i * i * 7 + i * 3) % 23 - 11) * (.4 + q * .9)).toFixed(1) + ' ' + (80 + (top - 82) * q * q).toFixed(1) + 'h.01'; }
      p.dust.setAttribute('d', dust);
      const y = 212 - 60 * part, side = v => 84 + 8 * (v - 136) / 72;
      p.pile.setAttribute('d', part > .01 ? `M${side(y + 6) + 2} ${y + 6}Q130 ${y - 9} ${258 - side(y + 6)} ${y + 6}L167 209Q166 213 160 213H100Q94 213 93 209z` : '');
    }
    if (scene === 'brew') {
      const part = clamp(outer), y = 207 - 46 * part, sway = move ? Math.sin(now / 192) * 1.2 : 0;
      p.coffee.setAttribute('d', part > .01 ? bowl(y, 208) : ''); p.crema.setAttribute('d', part > .03 ? bowl(y, Math.min(207, y + 5.5)) : '');
      p.cone.setAttribute('d', running ? `M104 76Q${123 + sway} 81 ${127.5 + sway} 99L${132.5 + sway} 99Q${137 + sway} 81 156 76Q130 82 104 76z` : '');
      p.stream.setAttribute('d', running ? `M${130 + sway} 96Q${130 - sway} ${(96 + y) / 2} 130 ${y + 1}` : '');
    }
  }
}
const timeScale = recipe => windowOf(recipe)?.[1] || 30;
const winPart = recipe => { const w = windowOf(recipe); return w && [w[0] / w[1], 1]; };
function numbers(box, first, under, second, below) {
  if (!box.firstChild) for (const unit of ['g', 's']) box.append(el('div', {}, el('b', {}, el('u'), el('i', {}, unit)), el('span')));
  [[first, under], [second, below]].forEach(([value, text], i) => { const cell = box.children[i]; cell.querySelector('u').textContent = value; cell.lastChild.textContent = text; });
}

// Record ------------------------------------------------------------------------------
const recipeOf = shot => catalog.recipes.find(r => r.id === shot?.recipe?.id);
const chosenRecipe = () => catalog.recipes.find(r => r.id === catalog.selected);
const shotName = shot => shot.recipe?.name || shot.bag?.name || 'Shot';
const liveRing = new Ring($('ring'), 'Weight and time, toward the recipe');
// With nothing running, Record shows the last real shot.
let resting = null;
async function rest() {
  const row = shots.find(s => s.elapsed >= 10) || shots[0];
  if (!row || resting?.id === row.id) return;
  resting = {id: row.id};
  try { resting = {...await read('shots/' + encodeURIComponent(row.id)), id: row.id}; render(); } catch { resting = null; }
}
const rec = {step: 'ready', outer: 0, inner: 0, goal: 0, at: 0, from: 0, dose: []};
// What the machine is doing, as one of the six pictures.
function stepNow() {
  const phase = state.recording ? state.phase : null, last = state.last_shot;
  if (phase === 'grinding') return 'grind';
  if (phase === 'ground') return 'ground';
  if (['taring', 'brewing', 'settling'].includes(phase)) return 'brew';
  if (state.warming != null) return 'heat';
  if (last && state.status === 'Shot saved' && Date.now() - new Date(last.start_utc || last.saved_at) < 6e5) return 'saved';
  return 'ready';
}
function renderRecord(off, fresh) {
  const live = state.live || {}, step = stepNow(), recipe = step === 'saved' ? judge(state.last_shot) : chosenRecipe(), rows = state.samples || [], last = state.last_shot, heard = performance.now();
  if (step !== rec.step) { if (!RecordValues.continues(rec.step, step)) rec.outer = rec.inner = 0; rec.warm = null; if (step === 'grind') rec.dose = []; }
  const idle = step === 'ready' && resting?.samples ? resting : null;
  if (step === 'ready') rest();
  rec.idle = idle && !fresh ? idle : null; rec.step = step; rec.recipe = rec.idle ? judge(idle) : recipe; rec.running = false; rec.phase = state.phase; rec.heard = heard;
  $('title').textContent = {heat: 'Warming up', ready: state.recording && !fresh ? 'Connecting' : state.recording ? ({steaming: 'Steaming', hot_water: 'Hot water', cleaning: 'Cleaning'}[state.phase] || 'Ready') : 'Record', grind: 'Grinding', ground: 'Ground', brew: 'Brewing', saved: 'Shot saved'}[step];
  let line = '';
  if (step === 'grind' || step === 'ground') {
    if (step === 'grind' && Number.isFinite(live.dose) && Number.isFinite(live.grind_elapsed) && live.grind_elapsed > (rec.dose.at(-1)?.[0] ?? -1)) rec.dose.push([live.grind_elapsed, Math.max(0, live.dose)]);
    rec.running = step === 'grind'; rec.goal = live.dose > 0 && live.dose_target > 0 ? live.dose / live.dose_target : step === 'ground' && !Number.isFinite(live.dose) ? rec.goal : 0;
    numbers($('nums'), num(Math.max(0, live.dose)), 'of ' + plain(live.dose_target) + ' g', num(live.grind_elapsed), step === 'grind' ? 'grinding' : 'grind time');
    if (step === 'ground') line = Number.isFinite(live.dose) ? 'Brew when you’re ready' : 'The cup moved before the dose settled';
  } else if (step === 'brew') {
    const weight = state.phase === 'taring' ? 0 : Math.max(0, live.weight || 0), target = live.yield_target || recipe?.yield_g;
    rec.running = state.phase === 'brewing' && weight >= .15; rec.goal = target > 0 ? weight / target : 0;
    rec.sec = RecordValues.seconds(state.phase, rows, live.stopped_seconds); rec.age = state.age || 0;
    numbers($('nums'), weight.toFixed(1), 'of ' + plain(target) + ' g', num(rec.sec), aim(recipe));
    if (state.phase === 'settling') line = 'Final drips'; else if (weight < .3) line = 'Waiting for the first drops';
  } else if (step === 'saved') {
    const target = last.recipe?.yield_g || last.yield_target;
    rec.goal = target > 0 ? last.settled_yield / target : 1; rec.sec = last.stop_elapsed;
    numbers($('nums'), num(last.settled_yield), 'of ' + plain(target) + ' g', num(last.stop_elapsed), aim(recipe));
  } else {
    if (rec.idle) {
      const target = idle.recipe?.yield_g || idle.yield_target || idle.settled_yield;
      rec.goal = target > 0 ? idle.settled_yield / target : 0; rec.sec = idle.stop_elapsed;
      numbers($('nums'), num(idle.settled_yield), 'of ' + plain(target) + ' g', num(idle.stop_elapsed), aim(rec.recipe));
    } else { rec.goal = 0; $('nums').replaceChildren(); }
    if (step === 'heat') { const s = state.warming; if (rec.warm == null || heard / 1000 - s < rec.warm || s < rec.seen) rec.warm = heard / 1000 - s; rec.seen = s; rec.heat = live.heating || [0, 0]; }
    else line = state.paired === false ? 'Pair your machine in Settings' : !state.recording ? (/^(Shot saved|Disconnected|Ready to record)$/.test(state.status || '') ? 'Press Start, then grind and brew' : state.status) : /^(Waiting for a shot|Shot saved)$/.test(state.status) ? 'Grind when you’re ready' : state.status;
  }
  $('rec-line').textContent = line;
  const temps = ['heat', 'ready'].includes(step) && fresh;
  stats($('rec-temps'), temps ? [['Brew', num(live.boiler, ' °C'), COPPER], ['Group', num(live.group, ' °C'), GREEN], ['Steam', num(live.steam, ' °C'), SLATE]] : []);
  // Graphs. Weight and flow are always here, and show the last shot until something new happens.
  const grinding = step === 'grind' || step === 'ground', heat = step === 'heat', done = step === 'saved' ? last : idle, brew = !grinding && !heat;
  $('flow-part').hidden = !brew;
  if (brew) {
    const live_now = step === 'brew', by = live_now ? recipe : judge(done), favourite = favouriteOf(by, step === 'saved' ? state.last_saved : done?.id), shown = live_now ? rows : done?.samples || [];
    const t = done && timing(by, done.stop_elapsed), at = done && (done.start_utc || done.saved_at);
    $('graph-title').textContent = idle ? 'Last shot, ' + (daysAgo(at) ? when(at) : clock(at)) : 'Cup weight, grams';
    $('graph-key').textContent = [idle && t ? t.off || 'On target' : '', favourite ? 'Dashed: your favourite' : ''].filter(Boolean).join(' · ');
    const seconds = Math.max(30, (windowOf(by)?.[1] || 0) + 5, shown.at(-1)?.[0] || 0);
    chart('live-graph', [favourite && dashed(favourite.curve), weightLine(shown, COPPER, {dot: live_now})].filter(Boolean), {target: (live_now ? live.yield_target : done?.yield_target) || by?.yield_g, floor: 40, step: 20, seconds, win: windowOf(by), empty: 'Your shot will draw itself here'});
    chart('flow-graph', [flowLine(flow(shown, live_now).filter(r => live_now || r[0] <= (done?.stop_elapsed ?? Infinity)), {dot: live_now})], {...flowOptions, seconds});
  } else if (grinding) {
    $('graph-title').textContent = 'Dose, grams'; $('graph-key').textContent = 'Dashed: target';
    chart('live-graph', [weightLine(rec.dose, COPPER, {dot: true, gap: 0})], {target: live.dose_target, floor: 20, step: 10, seconds: 10});
  } else if (heat) { $('graph-title').textContent = 'Boiler temperatures'; $('graph-key').textContent = ''; heatChart('live-graph'); }
  $('live-stats').hidden = step !== 'brew';
  if (step === 'brew') stats($('live-stats'), [['Cup flow', num(state.flow, ' g/s')], ['Water in', num(live.water, ' ml/s')], ['Brew boiler', num(live.boiler, ' °C')]]);
  // After a shot
  const saved = step === 'saved'; $('saved-note').hidden = $('after').hidden = !saved;
  if (saved) renderSaved(last);
  $('live-recipe').hidden = saved || (step === 'brew' && innerHeight < 600); renderLiveRecipe(step);
  // Buttons
  $('start').hidden = !!state.recording; $('start').disabled = off || state.paired === false;
  $('disconnect').hidden = !state.recording || state.stay; $('disconnect').disabled = off;
  $('stay').disabled = off || state.paired === false; $('stay').checked = !!state.stay; $('stay-note').hidden = !!state.recording;
}
function renderSaved(last) {
  const row = shots.find(s => s.id === state.last_saved) || {}, t = timing(judge(last), last.stop_elapsed), target = last.recipe?.yield_g || last.yield_target;
  const over = last.settled_yield - (last.recipe?.yield_max_g || target), under = target - last.settled_yield, close = over <= 1.5 && under <= 1.5, good = close && (!t || !t.off);
  const key = JSON.stringify([state.last_saved, row.taste, row.favourite, t, close]); if ($('saved-note').dataset.key === key) return; $('saved-note').dataset.key = key;
  const note = $('saved-note'); note.classList.toggle('off', !good);
  note.innerHTML = good ? '<svg viewBox="0 0 34 34" aria-hidden="true"><circle cx="17" cy="17" r="17" fill="#fff" opacity=".2"/><path d="M10 17.5l5 5 9.5-10.5" fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>' : '';
  const head = good ? (t ? 'Both rings on target' : 'On weight') : t?.off ? t.off[0].toUpperCase() + t.off.slice(1) + '. ' + t.tip : over > 1.5 ? num(over, ' g') + ' over your yield' : num(under, ' g') + ' under your yield';
  note.append(el('div', {}, el('strong', {}, head), el('span', {}, (good && t ? t.tip + ' ' : '') + 'Saved to your shots.')));
  tastePills($('live-taste'), ['Sour', 'Balanced', 'Bitter'], row.taste, taste => quickReview(state.last_saved, {taste}));
  $('live-favourite').textContent = row.favourite ? '★ Favourite' : '☆ Favourite'; $('live-favourite').onclick = () => quickReview(state.last_saved, {favourite: !row.favourite});
  $('live-open').onclick = () => openShot(state.last_saved);
}
function tastePills(box, names, chosen, pick) {
  if (chosen && !names.includes(chosen)) names = [...names, chosen];
  box.replaceChildren(...names.map(name => el('button', {type: 'button', ariaPressed: String(name === chosen), onclick: () => pick(name === chosen ? '' : name)}, name)));
}
async function quickReview(id, change) {
  try { const s = await read('shots/' + encodeURIComponent(id)); if (await act('review', {id, notes: s.notes || '', rating: s.rating || 0, favourite: !!s.favourite, recipe_id: null, ...change})) await load(); }
  catch (error) { message(error.message); }
}
let lastFrame = 0, replay = null;
function frame(now) {
  requestAnimationFrame(frame);
  const gone = Math.min(100, now - lastFrame), ease = still.matches ? 1 : 1 - Math.exp(-gone / 260); lastFrame = now;
  if (view === 'detail') drawReplay(now);
  if (view !== 'live') return;
  rec.outer += (clamp(rec.goal) - rec.outer) * ease;
  const step = rec.step, scale = timeScale(rec.recipe), win = winPart(rec.recipe);
  if (rec.idle) liveRing.draw({scene: 'brew', outer: rec.outer, inner: rec.sec / scale, win}, now);
  else if (step === 'heat') {
    rec.inner += (clamp(rec.heat?.[1] / 100) - rec.inner) * ease; rec.outer += (clamp(rec.heat?.[0] / 100) - rec.outer) * ease;
    liveRing.draw({scene: 'heat', outer: rec.outer, inner: rec.inner, color: SLATE, count: String(Math.max(0, Math.round(now / 1000 - rec.warm)))}, now);
  } else if (step === 'brew' || step === 'saved') {
    // Readings come twice a second. The clock runs on in between, but never far ahead of them.
    const sec = step === 'brew' && rec.phase === 'brewing' ? rec.sec + Math.min(1.2, rec.age + (now - rec.heard) / 1000) : rec.sec || 0;
    if (step === 'brew' && $('nums').children[1]) $('nums').children[1].querySelector('u').textContent = sec.toFixed(1);
    liveRing.draw({scene: 'brew', outer: rec.outer, inner: sec / scale, win, running: rec.running}, now);
  } else liveRing.draw({scene: 'grind', outer: rec.outer, running: rec.running}, now);
}
function renderLiveRecipe(step) {
  const recipe = chosenRecipe(), box = $('live-recipe'), full = !['grind', 'ground', 'brew'].includes(step), key = JSON.stringify([full, canApply(), state.tasks?.applied_recipe, recipe, bagOf(recipe), shots.length, new Date().getDate()]);
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  const pick = el('button', {onclick: () => show('recipes')}, recipe ? 'Change' : 'Choose a recipe');
  if (!recipe) { box.replaceChildren(el('div', {class: 'bar'}, el('p', {class: 'muted'}, 'No recipe chosen for the next shot'), pick)); return; }
  const bag = bagOf(recipe), days = bag?.roast_date ? ' · ' + many(daysSince(bag.roast_date), 'day') + ' since roast' : '';
  const info = el('div', {}, el('h2', {}, recipe.name), el('p', {class: 'muted'}, (!bag ? 'No bag set' : bag.name !== recipe.name ? bag.name : bag.brand || bag.name) + days));
  info.append(el('p', {class: 'facts'}, plain(recipe.dose_g) + ' → ' + range(recipe.yield_g, recipe.yield_max_g, ' g') + ' · ' + plain(recipe.brew_c) + ' °C · grind ' + recipe.grind + (windowOf(recipe) ? ' · ' + range(recipe.time_s, recipe.time_max_s, ' s') : '')));
  const applied = state.tasks?.applied_recipe === recipe.id;
  if (applied) info.append(el('p', {class: 'on-machine'}, '✓ On the machine'));
  box.replaceChildren(el('div', {class: 'quick'}, photo(recipe), info, full && el('div', {class: 'stack'}, !applied && canApply() && el('button', {class: 'primary', onclick: () => applyRecipe(recipe)}, 'Put on machine'), pick)));
}

// Screens --------------------------------------------------------------------------
function render() {
  const live = state.live || {}, fresh = state.recording && state.age != null && state.age < 4;
  $('status').textContent = !online ? 'Offline' : state.paired === false ? 'Not paired' : fresh ? 'Connected' : state.recording ? 'Connecting' : 'Not connected'; $('status').classList.toggle('on', !!fresh);
  const alert = !fresh ? '' : live.tank_missing ? 'The water tank is out.' : live.no_flow ? 'The machine reports no water flow.' : live.water_low ? 'The water tank is low.' : live.error ? 'The machine reports error E1 · 0x' + live.error.toString(16).toUpperCase().padStart(4, '0') + '.' : '';
  $('alert').textContent = alert; $('alert').hidden = !alert;
  const off = busy || !online || !!state.tasks?.job?.running;
  renderTask();
  if (view === 'live') renderRecord(off, fresh);
  if (view === 'care') renderCareLive();
  if (view === 'settings') {
    $('pair-card').hidden = !connection; $('integration-info').hidden = !connection; $('pair-pick').hidden = !connection?.can_pair;
    $('import-choose').disabled = off;
    renderMachine(off);
    $('version').textContent = state.version ? 'Meraki Companion for Home Assistant ' + state.version : '';
  }
}
const recipeFacts = recipe => [['Dose', plain(recipe.dose_g) + ' g'], ['Yield', range(recipe.yield_g, recipe.yield_max_g, ' g')], ['Time', range(recipe.time_s, recipe.time_max_s, ' s')], ['Grind', String(recipe.grind)], ['Temp', plain(recipe.brew_c) + ' °C'], ['Pre-inf.', {on: 'On', off: 'Off'}[recipe.preinfusion_mode] || 'Not set']];
function beanLines(recipe) {
  const bag = bagOf(recipe), mine = shots.filter(s => s.recipe?.id === recipe.id), beans = [];
  for (const [key, label, tail] of [['roast_date', 'Roasted', ' since roast'], ['opened_date', 'Opened', ' since opening']]) if (bag?.[key]) {
    const days = daysSince(bag[key]);
    beans.push(label + ' ' + dayOf(bag[key]).toLocaleDateString([], {month: 'short', day: 'numeric'}) + (days >= 0 ? ' · ' + many(days, 'day') + tail : ''));
  }
  if (!beans.length) beans.push(bag ? 'No dates set for this bag' : 'Edit this recipe to add its beans');
  beans.push(mine.length ? many(mine.length, 'shot') + ' · last one ' + num(mine[0].weight, ' g') + ' in ' + num(mine[0].elapsed, ' s') : 'No shots with this recipe yet');
  return beans;
}
function renderRecipes() {
  const rows = catalog.recipes; let recipe = rows.find(r => r.id === shown) || rows.find(r => r.id === catalog.selected) || rows[0];
  $('recipe-list').replaceChildren();
  if (!recipe) {
    $('recipe-main').replaceChildren(el('div', {class: 'card'}, el('p', {}, 'No recipes yet. Add one, or bring in your phone\'s recipes and bag photos from Settings.')));
    return;
  }
  const bag = bagOf(recipe), info = el('div'), facts = el('div', {class: 'stats three'}), beans = beanLines(recipe), chosen = catalog.selected === recipe.id, picture = photo(recipe);
  if (chosen) picture.append(el('div', {class: 'badge'}, 'Your next shot'));
  stats(facts, recipeFacts(recipe));
  info.append(el('h2', {}, recipe.name), el('p', {class: 'muted'}, beanName(bag) || 'No bag set'), facts, el('p', {class: 'muted pre gap-top'}, beans.join('\n')));
  if (recipe.notes) info.append(el('h3', {}, 'Notes'), el('p', {class: 'muted pre'}, recipe.notes));
  const use = el('button', {}, chosen ? 'Don\'t use for next shot' : 'Use for next shot');
  use.onclick = async () => { if (await act('recipe-select', {id: chosen ? null : recipe.id}, chosen ? 'No recipe selected' : 'Your next shot will be saved with ' + recipe.name + '.')) await load(); };
  info.append(el('div', {class: 'pair'}, canApply() ? el('button', {class: 'primary', onclick: () => applyRecipe(recipe)}, 'Put on machine') : use, el('button', {onclick: () => edit(recipe)}, 'Edit')));
  if (canApply()) info.append(el('div', {class: 'gap-top'}, use));
  $('recipe-main').replaceChildren(el('div', {class: 'card featured'}, picture, info));
  if (rows.length > 1) for (const r of rows) {
    const card = el('button', {ariaPressed: r === recipe}, photo(r), el('div', {}, el('strong', {}, r.name), el('br'), el('span', {class: 'muted'}, plain(r.dose_g) + ' → ' + range(r.yield_g, r.yield_max_g, ' g') + (r.id === catalog.selected ? ' · next' : ''))));
    card.onclick = () => { shown = r.id; message(''); renderRecipes(); $('recipe-main').scrollIntoView({block: 'nearest'}); };
    $('recipe-list').append(card);
  }
}

// Shots ------------------------------------------------------------------------------
function svg(name, props, ...children) { const node = document.createElementNS(SVG, name); for (const [k, v] of Object.entries(props)) node.setAttribute(k, v); node.append(...children); return node; }
function spark(shot) {
  const curve = shot.curve, win = windowOf(judge(shot)), end = Math.max(1, curve.at(-1)?.[0] || 1, win?.[1] || 0), high = Math.max(1, ...curve.map(r => r[1])) * 1.06;
  const x = t => 2 + 92 * t / end, y = v => 50 - 46 * Math.max(0, v) / high, line = trace(curve.map(r => [x(r[0]), y(r[1])]));
  const node = svg('svg', {viewBox: '0 0 96 54', width: 96, height: 54, 'aria-hidden': 'true'});
  if (win) node.append(svg('rect', {x: x(win[0]), y: 2, width: x(win[1]) - x(win[0]), height: 48, fill: '#d5e9dd'}));
  if (curve.length) node.append(svg('path', {d: line + `L${x(curve.at(-1)[0])} 50L2 50z`, fill: COPPER, opacity: .16}), svg('path', {d: line, fill: 'none', stroke: COPPER, 'stroke-width': 2.5, 'stroke-linejoin': 'round', 'stroke-linecap': 'round'}));
  return node;
}
const dayName = utc => { const d = daysAgo(utc); return d < 1 ? 'Today' : d === 1 ? 'Yesterday' : new Date(utc).toLocaleDateString([], {weekday: 'long', month: 'short', day: 'numeric', year: new Date(utc).getFullYear() === new Date().getFullYear() ? undefined : 'numeric'}); };
const clock = utc => new Date(utc).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'});
let onlyFavourites = false;
function renderShots() {
  const rows = shots.filter(s => !onlyFavourites || s.favourite), list = $('shot-list'); let day = '';
  list.replaceChildren();
  for (const s of rows.slice(0, shotLimit)) {
    const name = dayName(s.saved_at), t = timing(judge(s), s.elapsed);
    if (name !== day) { day = name; list.append(el('h3', {}, name)); }
    const title = el('strong', {}, shotName(s)); if (s.favourite) title.append(el('span', {class: 'star'}, ' ★'));
    const card = el('button', {}, spark(s), el('span', {}, title, el('small', {}, clock(s.saved_at) + (s.taste ? ' · ' + s.taste : '')), t && el('small', {class: t.off ? 'off' : 'hit'}, t.off || 'On target')), el('span', {}, el('strong', {}, num(s.weight, ' g')), num(s.elapsed, ' s')));
    card.onclick = () => openShot(s.id); list.append(card);
  }
  if (!rows.length) list.append(el('p', {class: 'muted'}, shots.length ? 'No favourites yet.' : 'Your first shot will appear here.'));
  $('more-shots').hidden = rows.length <= shotLimit; $('compare').disabled = shots.length < 2;
  const [all, favourites] = $('shot-filter').children; all.setAttribute('aria-pressed', !onlyFavourites); favourites.setAttribute('aria-pressed', onlyFavourites);
  drawDialing();
}
// The last shots of one recipe against its time window.
function drawDialing() {
  const box = $('dialing'), recipe = [chosenRecipe(), ...catalog.recipes].find(r => windowOf(r) && shots.filter(s => s.recipe?.id === r.id).length > 2);
  box.hidden = !recipe; if (!recipe) return;
  const rows = shots.filter(s => s.recipe?.id === recipe.id && s.elapsed >= 10).slice(0, 14).reverse(), win = windowOf(recipe), width = Math.max(260, (box.clientWidth || $('shots').clientWidth) - 30), height = 132;
  if (rows.length < 3) { box.hidden = true; return; }
  const times = rows.map(s => s.elapsed), low = Math.min(win[0], ...times) - 1.5, high = Math.max(win[1], ...times) + 1.5;
  const x = i => 40 + (width - 60) * i / (rows.length - 1), y = v => 8 + 96 * (high - v) / (high - low);
  const node = svg('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': 'Brew times of the last shots against the time window'});
  node.append(svg('rect', {x: 28, y: y(win[1]), width: width - 32, height: y(win[0]) - y(win[1]), rx: 6, fill: '#d5e9dd'}), svg('path', {d: trace(rows.map((s, i) => [x(i), y(s.elapsed)])), fill: 'none', stroke: '#a9b9af', 'stroke-width': 1.5}));
  rows.forEach((s, i) => { const dot = svg('circle', {cx: x(i), cy: y(s.elapsed), r: i === rows.length - 1 ? 8 : 6, fill: timing(recipe, s.elapsed).off ? COPPER : GREEN}); dot.style.cursor = 'pointer'; dot.onclick = () => openShot(s.id); node.append(dot); });
  for (const v of win) { const label = svg('text', {x: 22, y: y(v) + 4, 'text-anchor': 'end', 'font-size': 12, fill: '#56635b'}); label.textContent = plain(v); node.append(label); }
  const note = svg('text', {x: 28, y: 126, 'font-size': 13, 'font-weight': 600, fill: GREEN}); note.textContent = 'Green band: your ' + plain(win[0]) + '–' + plain(win[1]) + ' s window'; node.append(note);
  box.replaceChildren(el('div', {class: 'key'}, el('h2', {}, 'Dialing in'), el('span', {}, recipe.name + ', last ' + rows.length)), node);
}
const replayRing = new Ring($('replay'), 'Replay this shot');
async function openShot(id) {
  try { current = {id, ...await read('shots/' + encodeURIComponent(id))}; } catch (error) { message(error.message); return; }
  replay = null; show('detail'); const s = current, at = s.start_utc || s.saved_at;
  $('title').textContent = 'Shot details'; $('detail-name').textContent = shotName(s);
  $('detail-caption').textContent = [dayName(at) + ', ' + clock(at), s.bag?.name === s.recipe?.name && s.bag?.age_days != null ? many(s.bag.age_days, 'day') + (s.bag.age_basis === 'opened' ? ' since opening' : ' since roast') : bagAge(s.bag), s.source === 'phone' ? 'from your phone' : '', s.tank_removed ? 'the tank was removed' : '', s.no_water_flow ? 'no water flow reported' : ''].filter(Boolean).join(' · ');
  const form = $('review-form').elements, known = recipeOf(s);
  form.recipe_id.replaceChildren(new Option(s.recipe && !known ? s.recipe.name + ' (as saved)' : 'No recipe', ''), ...catalog.recipes.map(r => new Option(r.name, r.id)));
  form.recipe_id.value = known?.id || ''; form.notes.value = s.notes || ''; form.rating.value = s.rating || 0;
  $('detail-image').href = './shots/' + encodeURIComponent(id) + '/image.png';
  drawShot();
}
function drawShot() {
  const s = current; if (!s || view !== 'detail') return;
  const recipe = judge(s);
  const stop = s.stop_elapsed ?? s.samples.at(-1)[0], target = s.recipe?.yield_g || s.yield_target, win = windowOf(recipe), favourite = favouriteOf(s.recipe, s.id), seconds = Math.max(30, (win?.[1] || 0) + 4);
  $('favourite').textContent = s.favourite ? '★ Favourite' : '☆ Favourite'; $('favourite').setAttribute('aria-pressed', !!s.favourite);
  tastePills($('detail-taste'), ['Sour', 'Balanced', 'Bitter', 'Liked', 'Sharp', 'Harsh/dry'], s.taste, taste => saveReview({taste}));
  if (!replay) numbers($('detail-nums'), num(s.settled_yield ?? s.samples.at(-1)[1]), target ? 'of ' + plain(target) + ' g' : 'in the cup', num(stop), aim(recipe));
  $('detail-key').textContent = favourite ? 'Dashed: your favourite' : '';
  const upto = replay ? s.samples.filter(r => r[0] <= replay.t) : s.samples;
  chart('detail-graph', [favourite && dashed(favourite.curve), weightLine(upto, COPPER, {dot: !!replay})].filter(Boolean), {target, floor: 40, step: 20, seconds: Math.max(seconds, s.samples.at(-1)[0]), win});
  chart('detail-flow', [flowLine((s.flow ||= flow(s.samples).filter(r => r[0] <= stop)).filter(r => !replay || r[0] <= replay.t))], {...flowOptions, seconds: Math.max(seconds, s.samples.at(-1)[0]), times: false});
  const t = timing(recipe, stop); $('detail-hint').hidden = !t?.off;
  if (t?.off) $('detail-hint').replaceChildren(el('strong', {}, t.off + '. ' + t.tip), favourite ? 'Your favourite with this recipe ran ' + num(favourite.elapsed, ' s') + '.' : 'Only a suggestion. Your taste decides.');
  const dose = s.grind?.settled_dose_g ?? s.recipe?.dose_g ?? s.dose_target, cup = s.settled_yield, drip = RecordValues.firstDrip(s.samples, s.stop_elapsed), boiler = s.samples[0][2] || s.boiler_start;
  stats($('detail-stats'), [[s.grind?.settled_dose_g ? 'Dose, weighed' : 'Dose, target', num(dose, ' g')], ['Ratio', dose > 0 && cup > 0 ? '1 : ' + (cup / dose).toFixed(2) : '—'], ['Grind', String(s.grind_setting ?? s.recipe?.grind ?? '—')], ['First drip', num(drip, ' s')], ['Boiler', num(boiler || NaN, ' °C')], ['Set to', Number.isFinite(s.target) ? plain(s.target) + ' °C' : '—']]);
}
// Replays the pour from the saved readings, at the speed it happened.
function drawReplay(now) {
  const s = current; if (!s) return;
  const recipe = judge(s), stop = s.stop_elapsed ?? s.samples.at(-1)[0], target = s.recipe?.yield_g || s.yield_target || s.settled_yield || 1, scale = timeScale(recipe), win = winPart(recipe), end = s.samples.at(-1)[0];
  if (!replay) { replayRing.draw({scene: 'brew', outer: (s.settled_yield ?? s.samples.at(-1)[1]) / target, inner: stop / scale, win, play: true}, now); return; }
  const t = replay.t = (now - replay.start) / 1000;
  if (t >= end) { replay = null; drawShot(); return; }
  const i = Math.max(1, s.samples.findIndex(r => r[0] >= t)), a = s.samples[i - 1], b = s.samples[i], w = Math.max(0, a[1] + (b[1] - a[1]) * clamp((t - a[0]) / (b[0] - a[0] || 1)));
  replayRing.draw({scene: 'brew', outer: w / target, inner: Math.min(t, stop) / scale, win, running: w >= .15 && t < stop + 1}, now);
  numbers($('detail-nums'), w.toFixed(1), 'of ' + plain(target) + ' g', Math.min(t, stop).toFixed(1), aim(recipe));
  if (now - (replay.drawn || 0) > 100) { replay.drawn = now; drawShot(); }
}
$('replay').onclick = () => { replay = replay ? null : {start: performance.now(), t: 0}; drawShot(); };
async function saveReview(extra = {}) {
  const form = $('review-form').elements, id = current.id;
  const body = {id, notes: form.notes.value, rating: Number(form.rating.value), favourite: !!current.favourite, recipe_id: form.recipe_id.value || null, ...extra};
  if (await act('review', body, 'Saved')) { const y = scrollY; await load(); await openShot(id); scrollTo(0, y); message('Saved', true); }
}
async function compare(id) {
  const from = Math.max(0, shots.findIndex(s => s.id === id)), other = favouriteOf(shots[from].recipe, shots[from].id) || shots[(from + 1) % shots.length];
  for (const pick of ['first-shot', 'second-shot']) $(pick).replaceChildren(...shots.map(s => new Option((s.favourite ? '★ ' : '') + shotName(s) + ' · ' + when(s.saved_at), s.id)));
  $('first-shot').value = shots[from].id; $('second-shot').value = other.id;
  show('comparison'); drawCompare();
}
async function drawCompare() {
  try {
    const [a, b] = await Promise.all(['first-shot', 'second-shot'].map(id => read('shots/' + encodeURIComponent($(id).value))));
    chart('compare-graph', [weightLine(a.samples), weightLine(b.samples, GREEN, {fill: false})], {floor: 40, step: 20, seconds: 30});
    stats($('compare-stats'), [['Copper', num(a.settled_yield, ' g') + ' in ' + num(a.stop_elapsed, ' s'), COPPER], ['Green', num(b.settled_yield, ' g') + ' in ' + num(b.stop_elapsed, ' s'), GREEN]]);
  } catch (error) { message(error.message); }
}

// Recipe editor ------------------------------------------------------------------
function newId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16)); bytes[6] = bytes[6] & 15 | 64; bytes[8] = bytes[8] & 63 | 128;
  return Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('').replace(/(.{8})(.{4})(.{4})(.{4})(.{12})/, '$1-$2-$3-$4-$5');
}
const FIELDS = ['name', 'dose_g', 'grind', 'yield_g', 'yield_max_g', 'time_s', 'time_max_s', 'brew_c', 'notes'];
function edit(recipe) {
  draft = recipe ? structuredClone(recipe) : {id: newId(), name: '', dose_g: 18, yield_g: 36, grind: 12, brew_c: 92, notes: ''};
  draftPhoto = draft.record_photo || ''; const form = $('recipe-form').elements;
  for (const key of FIELDS) form[key].value = draft[key] ?? '';
  form.preinfusion_mode.value = draft.preinfusion_mode || 'keep';
  $('bag-pick').replaceChildren(new Option('No bag', ''), ...catalog.bags.map(b => new Option(beanName(b), b.id)), new Option('New bag…', 'new'));
  $('bag-pick').value = bagOf(draft) ? draft.bag_id : ''; fillBag();
  $('editor-title').textContent = recipe ? 'Edit recipe' : 'New recipe'; $('recipe-delete').hidden = !recipe;
  show('editor'); drawDraft();
}
function fillBag() {
  const key = $('bag-pick').value, bag = catalog.bags.find(b => b.id === key) || {};
  $('bag-fields').hidden = !key;
  $('bag-brand').value = bag.brand || ''; $('bag-name').value = bag.name || ''; $('bag-roast').value = bag.roast_date || ''; $('bag-opened').value = bag.opened_date || '';
}
function drawDraft() { $('edit-photo').replaceChildren(...photo({...draft, record_photo: draftPhoto}).childNodes); $('photo-remove').hidden = !draftPhoto; }
$('bag-pick').onchange = fillBag; $('new-recipe').onclick = () => edit();
$('photo-choose').onclick = () => $('photo-file').click(); $('photo-remove').onclick = () => { draftPhoto = ''; drawDraft(); };
async function picture(file) {
  const url = URL.createObjectURL(file), image = new Image();
  try { image.src = url; await image.decode(); } catch { throw Error('That file is not a picture this browser can open.'); } finally { setTimeout(() => URL.revokeObjectURL(url), 1000); }
  return image;
}
$('photo-file').onchange = async event => {
  const file = event.target.files[0]; event.target.value = ''; if (!file) return;
  try {
    const image = await picture(file), longest = Math.max(image.naturalWidth, image.naturalHeight); let blob;
    for (const [size, quality] of [[1000, .82], [900, .72], [760, .7], [600, .65], [440, .6]]) {
      const scale = Math.min(1, size / longest), canvas = el('canvas', {width: Math.round(image.naturalWidth * scale), height: Math.round(image.naturalHeight * scale)});
      const ctx = canvas.getContext('2d'); ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, canvas.width, canvas.height); ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
      blob = await new Promise(done => canvas.toBlob(done, 'image/jpeg', quality));
      if (blob && blob.size <= 96 * 1024) break;
    }
    draftPhoto = (await send('photo', blob)).id; drawDraft(); message('');
  } catch (error) { message(error.message); }
};
$('recipe-form').onsubmit = async event => {
  event.preventDefault(); const form = event.target.elements, recipe = {...draft};
  for (const key of FIELDS) {
    const value = form[key].value.trim();
    if (key === 'name' || key === 'notes') recipe[key] = value; else if (value === '') delete recipe[key]; else recipe[key] = Number(value);
  }
  if (('time_s' in recipe) !== ('time_max_s' in recipe)) { message('Fill in both times, or leave both empty.'); return; }
  recipe.shot_time_window = 'time_s' in recipe; recipe.preinfusion_mode = form.preinfusion_mode.value;
  delete recipe.record_photo;
  if (draftPhoto) { recipe.record_photo = draftPhoto; recipe.record_background = 'photo'; } else if (recipe.record_background === 'photo') recipe.record_background = 'standard';
  const key = $('bag-pick').value; let bag; delete recipe.bag_id;
  if (key) {
    if (!$('bag-name').value.trim()) { message('Enter the name of the beans, or choose No bag.'); return; }
    bag = {id: key === 'new' ? newId() : key, brand: $('bag-brand').value, name: $('bag-name').value, roast_date: $('bag-roast').value, opened_date: $('bag-opened').value};
  }
  if (await act('recipe-save', {recipe, bag})) { shown = recipe.id; await load(); show('recipes'); message('Recipe saved', true); }
};
$('recipe-delete').onclick = () => ask('Delete this recipe?', 'Your saved shots keep their own copy of it.', 'Delete', async () => { if (await act('recipe-delete', {id: draft.id})) { shown = null; await load(); show('recipes'); message('Recipe deleted', true); } });

// Dialogs ---------------------------------------------------------------------------
function open(title, ...children) { $('dialog').replaceChildren(el('h2', {}, title), ...children); if (!$('dialog').open) $('dialog').showModal(); }
const close = () => $('dialog').close();
const cancel = () => el('button', {type: 'button', onclick: close}, 'Cancel');
function ask(title, text, yes, then) { open(title, el('p', {}, text), el('div', {class: 'row gap-top'}, el('button', {class: 'primary', onclick: () => { close(); then(); }}, yes), cancel())); }
function formDialog(title, fields, save) {
  const form = el('form', {class: 'form'}, ...fields, el('p', {class: 'danger wide', id: 'dialog-error'}), el('div', {class: 'row wide'}, el('button', {class: 'primary'}, 'Save'), cancel()));
  form.onsubmit = async event => {
    event.preventDefault();
    try { await send('care', save(form.elements)); close(); await loadCare(); message('Saved', true); } catch (error) { $('dialog-error').textContent = error.message; }
  };
  open(title, form);
}
const field = (label, props, wide) => el('label', {class: wide ? 'wide' : ''}, label, el('input', props));

// Care --------------------------------------------------------------------------------
const WATER = {tap: 'Tap', filtered: 'Filtered tap', ro_minerals: 'RO + minerals', ro_plain: 'RO (nothing added)', distilled_minerals: 'Distilled + minerals', distilled_plain: 'Distilled (nothing added)', softened_tap: 'Softened tap', bottled_spring: 'Bottled spring', ro: 'RO (minerals not recorded)', distilled: 'Distilled (minerals not recorded)'};
const HISTORY = {backflush: 'Backflush', descale: 'Descale', water: 'Water', steam: 'Steam', hot_water: 'Hot water', group_flush: 'Group flush', no_water_flow: 'Flow faults'};
const latest = kind => care.events.find(e => e.kind === kind);
const liters = value => value.toFixed(1) + ' L';
async function loadCare() { try { care = await read('care'); renderCare(); } catch (error) { message(error.message); } render(); }
function backflushDue() {
  const last = latest('backflush'), {days, shots: limit} = care.reminder;
  if (!last) return {short: 'No backflush logged yet', due: '', part: 0};
  const gone = Math.max(0, daysAgo(last.utc)), used = care.shots_since_backflush, part = Math.max(gone / days, used / limit);
  if (part >= 1) return {short: 'Backflush is due', due: 'Due now', part: 1};
  const due = 'Due in ' + many(days - gone, 'day') + ' or ' + many(limit - used, 'shot'); return {short: 'Backflush ' + due.toLowerCase(), due, part};
}
function renderCare() {
  const back = latest('backflush'), scale = latest('descale'), water = latest('water'), due = backflushDue(), p = care.profile, t = care.totals;
  $('backflush-text').textContent = back ? 'Last done ' + ago(back.utc) + '. ' + due.due + '.' : 'None logged yet. Run the machine\'s own Backflush program, then mark it here.';
  $('descale-text').textContent = scale ? 'Last done ' + ago(scale.utc) + ' · ' + liters(care.water_since_descale) + ' of water logged since' : 'No descale logged yet. Follow Meraki\'s own instructions on the machine, then mark it here.';
  $('water-text').textContent = [WATER[p.water], p.product, p.hardness_ppm != null ? p.hardness_ppm + ' ppm' : p.hardness_dh != null ? p.hardness_dh + ' °dH' : ''].filter(Boolean).join(' · ') + (water ? '. Last batch ' + longDay(water.utc) + ', ' + liters(water.amount_l) : '. No water logged yet');
  $('care-totals').replaceChildren(...[[String(t.shots), 'shots'], [t.ground_g >= 1000 ? (t.ground_g / 1000).toFixed(2) + ' kg' : num(t.ground_g, ' g'), 'ground'], [String(t.backflushes), 'backflushes'], [String(t.descales), 'descales'], [liters(t.water_l), 'water']].map(([value, name]) => el('div', {}, el('strong', {}, value), name)));
  const used = care.shots_since_backflush ?? 0, limit = care.reminder.shots, ring = svg('svg', {viewBox: '0 0 110 110', role: 'img', 'aria-label': used + ' of ' + limit + ' shots since the last backflush'});
  ring.append(svg('circle', {cx: 55, cy: 55, r: 44, fill: 'none', stroke: '#e3ebe5', 'stroke-width': 10}));
  if (back && due.part > 0) ring.append(svg('circle', {cx: 55, cy: 55, r: 44, fill: 'none', stroke: due.part >= 1 ? COPPER : GREEN, 'stroke-width': 10, 'stroke-linecap': 'round', 'stroke-dasharray': clamp(due.part) * 276.5 + ' 600', transform: 'rotate(-90 55 55)'}));
  [[back ? String(used) : '—', 58, 28, 700, '#16201b'], ['of ' + limit, 74, 12, 400, '#56635b']].forEach(([value, y, size, weight, fill]) => { const label = svg('text', {x: 55, y, 'text-anchor': 'middle', 'font-size': size, 'font-weight': weight, fill}); label.textContent = value; ring.append(label); });
  $('backflush-ring').replaceChildren(ring);
  $('care-previous').textContent = t.previous.map(m => 'Previous machine: ' + many(m.shots, 'shot') + ' until ' + longDay(m.until)).join('. ');
}
const HEAT = [['Brew', 'boiler', COPPER], ['Group', 'group', GREEN], ['Steam', 'steam', SLATE]];
function heatChart(id) {
  const points = care?.heat.points || [];
  chart(id, HEAT.map(([, , color], i) => ({color, thin: i === 2, dash: [[], [], [7, 7]][i], dot: !i, rows: points.map(p => Object.assign([p[0], p[i + 1]], {gap: p[4]}))})), {unit: '°', low: 20, floor: 120, step: 20, seconds: 60, times: false, empty: 'Turn on Stay connected before you switch the machine on'});
}
let heatZero = null, heatLast = 0;
function renderCareLive() {
  if (!care) return;
  const fresh = state.recording && state.age != null && state.age < 4, points = care.heat.points, last = points.at(-1);
  stats($('heat-now'), HEAT.map(([name, key, color], i) => [name, fresh ? num(state.live[key], ' °C') : last ? num(last[i + 1], ' °C') : '—', color]));
  heatChart('heat-graph');
  const warming = fresh && last && !care.heat.utc && !care.heat.ready && !care.heat.asleep;
  // Readings are stored every two seconds. The count runs on in between.
  if (!warming) heatZero = null;
  else if (heatZero === null || Date.now() / 1000 - last[0] < heatZero || last[0] < heatLast) heatZero = Date.now() / 1000 - last[0];
  heatLast = last ? last[0] : 0;
  $('heat-count').textContent = last ? Math.round(warming ? Date.now() / 1000 - heatZero : last[0]) + ' s' : '';
  $('heat-tag').textContent = !last ? '' : care.heat.utc ? 'Ready at ' + (daysAgo(care.heat.utc) ? when(care.heat.utc) : clock(care.heat.utc)) : warming ? 'Warming up' : 'Ready was not seen';
}
function describe(e) {
  const time = Math.round(e.duration_s) + ' s', ml = Number.isFinite(e.ml) ? ' · ' + Math.round(e.ml) + ' ml' : '';
  return {backflush: () => many(e.cycles, 'cycle') + (e.source === 'auto' ? ' · seen by the App' : ''), descale: () => 'Descaled', water: () => e.amount_l.toFixed(2) + ' L · ' + (WATER[e.water] || 'Water') + (e.product ? ' · ' + e.product : ''), steam: () => time, hot_water: () => time + ml + (e.interrupted ? ' · interrupted' : ''), group_flush: () => time + ml, no_water_flow: () => 'No water flow', tank_removed: () => 'Tank removed during ' + (e.activity === 'shot' ? 'a shot' : 'hot water')}[e.kind]?.() || e.kind;
}
function history(kind) {
  const rows = care.events.filter(e => e.kind === kind || (kind === 'no_water_flow' && e.kind === 'tank_removed'));
  const list = el('div', {class: 'log'}, ...rows.slice(0, 200).map(e => {
    const row = el('div', {}, el('span', {}, describe(e), el('br'), el('span', {class: 'muted'}, when(e.utc))));
    if ((e.source || 'manual') === 'manual') row.append(el('button', {class: 'danger', onclick: () => ask('Delete this entry?', describe(e) + ', ' + when(e.utc), 'Delete', async () => { if (await act('care', {do: 'delete', id: e.id}, 'Entry deleted')) await loadCare(); })}, 'Delete'));
    return row;
  }));
  open(HISTORY[kind], rows.length ? list : el('p', {}, 'Nothing here yet.'), el('div', {class: 'row gap-top'}, el('button', {onclick: close}, 'Close')));
}
const waterPick = value => { const s = el('select', {name: 'water'}, ...Object.entries(WATER).map(([k, v]) => new Option(v, k))); s.value = value; return el('label', {class: 'wide'}, 'Water', s); };
const additive = value => field('Additives (optional)', {name: 'product', maxLength: 80, value: value || ''}, true);
const optional = input => input.value === '' ? null : Number(input.value);
const dialogs = {
  backflush() {
    const done = cycles => async () => { close(); if (await act('care', {do: 'backflush', cycles}, 'Backflush logged')) await loadCare(); };
    open('Log a backflush', el('p', {}, 'How many cycles did the machine run?'), el('div', {class: 'row gap-top'}, el('button', {class: 'primary', onclick: done(2)}, '2 cycles'), el('button', {onclick: done(1)}, '1 cycle'), cancel()));
  },
  descale() { ask('Log a descale?', 'This only adds a note. It does not start anything on the machine.', 'Mark done', async () => { if (await act('care', {do: 'descale'}, 'Descale logged')) await loadCare(); }); },
  reminder() { formDialog('Backflush reminder', [field('Every (days)', {name: 'days', type: 'number', min: 1, max: 365, required: true, value: care.reminder.days}), field('Or every (shots)', {name: 'shots', type: 'number', min: 1, max: 10000, required: true, value: care.reminder.shots})], f => ({do: 'reminder', days: Number(f.days.value), shots: Number(f.shots.value)})); },
  profile() { const p = care.profile; formDialog('My water', [waterPick(p.water), additive(p.product), field('Hardness (ppm, optional)', {name: 'ppm', type: 'number', step: 'any', min: 0, value: p.hardness_ppm ?? ''}), field('Hardness (°dH, optional)', {name: 'dh', type: 'number', step: 'any', min: 0, value: p.hardness_dh ?? ''})], f => ({do: 'profile', water: f.water.value, product: f.product.value, hardness_ppm: optional(f.ppm), hardness_dh: optional(f.dh)})); },
  water() {
    const local = new Date(Date.now() - new Date().getTimezoneOffset() * 6e4).toISOString().slice(0, 16), amount = field('Liters', {name: 'amount', type: 'number', step: 'any', min: .01, max: 100, required: true, value: '3.785'});
    const quick = el('div', {class: 'row wide'}, ...[['1 gal', 3.785], ['½ gal', 1.893], ['1 L', 1], ['2 L', 2]].map(([label, value]) => el('button', {type: 'button', onclick: () => { amount.querySelector('input').value = value; }}, label)));
    formDialog('Log water', [waterPick(care.profile.water), additive(care.profile.product), amount, field('When', {name: 'at', type: 'datetime-local', required: true, value: local}), quick], f => ({do: 'water', amount_l: Number(f.amount.value), water: f.water.value, product: f.product.value, utc: new Date(Math.min(Date.now(), new Date(f.at.value))).toISOString()}));
  },
};
document.querySelectorAll('[data-care]').forEach(b => b.onclick = () => care && dialogs[b.dataset.care]());
document.querySelectorAll('[data-history]').forEach(b => b.onclick = () => care && history(b.dataset.history));

// Pairing ----------------------------------------------------------------------------
// The picture is read in this browser. Only the pairing it holds goes to this App.
let decoder = null;
function loadDecoder() {
  decoder ??= new Promise((done, fail) => document.head.append(el('script', {src: './jsQR.js', onload: () => done(window.jsQR), onerror: () => { decoder = null; fail(Error('Could not load the code reader. Try again.')); }})));
  return decoder;
}
async function readCode(file) {
  const scan = await loadDecoder(), image = await picture(file), longest = Math.max(image.naturalWidth, image.naturalHeight), tried = new Set();
  for (const size of [longest, 2400, 1600, 1100, 800]) {
    const scale = Math.min(1, size / longest, 4000 / longest), width = Math.round(image.naturalWidth * scale), height = Math.round(image.naturalHeight * scale);
    if (tried.has(width)) continue; tried.add(width);
    const ctx = el('canvas', {width, height}).getContext('2d', {willReadFrequently: true});
    ctx.fillStyle = 'white'; ctx.fillRect(0, 0, width, height); ctx.drawImage(image, 0, 0, width, height);
    const found = scan(ctx.getImageData(0, 0, width, height).data, width, height);
    if (found?.data) return found.data;
    await new Promise(next => setTimeout(next));
  }
  throw Error('No code found in that picture. Make the code window bigger and take a new screenshot.');
}
$('pair-choose').onclick = () => $('pair-file').click();
$('pair-file').onchange = async event => {
  const file = event.target.files[0]; event.target.value = ''; if (!file) return;
  message('Reading the code…', true);
  try {
    const text = await readCode(file); let data; try { data = JSON.parse(text); } catch { data = null; }
    if (data?.protocol !== 'rp-secure-stream-v1') throw Error('That is a different kind of code. Use the Pair phone code from the Mac setup.');
    if (!data.host) throw Error('This code has no machine address. Show the code again from the latest Mac setup.');
    if (await act('pair', data, 'Paired. You can delete the screenshot now.')) { state.paired = true; render(); }
  } catch (error) { message(error.message); }
};

// The machine: pairing, software, setup and recipes. Each starts here, with a button ----------
// Only the App's own page gets tasks. Elsewhere these buttons never show.
const canApply = () => !!state.tasks && state.paired !== false;
async function task(name, body = {}) {
  if (await act('task/' + name, body)) { window.scrollTo({top: 0, behavior: still.matches ? 'auto' : 'smooth'}); refreshNow(); return true; }
  return false;
}
function renderTask() {
  const job = state.tasks?.job, change = state.tasks?.change, running = !!job?.running;
  $('task').hidden = !job || (!!change && !running && !job.ok); $('task').classList.toggle('bad', !!job && !running && !job.ok);
  if (job) {
    $('task-text').textContent = job.text + (running && !/[.…]$/.test(job.text) ? '…' : ''); $('task-close').hidden = running; $('task-bar').hidden = !running;
    $('task-bar').classList.toggle('waiting', job.part == null); $('task-bar').firstElementChild.style.width = (job.part ?? 0) * 100 + '%';
  }
  $('change').hidden = !change || running;
  if (change) { $('change-title').textContent = change.name + ' was not finished'; $('change-text').textContent = change.text || ''; $('change-check').hidden = !change.can_check; }
  $('change-check').disabled = $('change-done').disabled = busy || !online;
}
function renderMachine(off) {
  const tasks = state.tasks, paired = state.paired !== false, soft = tasks?.software || {}, job = tasks?.job;
  $('pair-state').textContent = paired ? 'Paired. Press Pair with this machine again if Companion was newly installed on it. Your phone stays paired.' : 'Not paired yet. Companion must already be on the machine. If it is still stock, use Set up your Meraki below.';
  $('pair-choose').disabled = off || state.recording;
  $('software-card').hidden = !tasks || (!paired && !tasks.removal_pending); $('setup-card').hidden = !tasks || !connection?.can_pair; $('startup-backup').hidden = !soft.backup;
  if (!tasks) { $('find').hidden = $('pair').hidden = true; return; }
  if (tasks.host && !$('host').dataset.set) { $('host').value = tasks.host; $('host').dataset.set = '1'; }
  for (const id of ['find', 'pair', 'look', 'update', 'remove', 'kit-choose', 'check']) $(id).disabled = off;
  const found = job?.kind === 'find' && job.found || [], mark = found.join();
  if ($('found').dataset.key !== mark) {
    $('found').dataset.key = mark;
    $('found').replaceChildren(...found.map(host => el('button', {type: 'button', onclick: () => { $('host').value = host; $('host').dataset.set = '1'; $('found').replaceChildren(); $('found').dataset.key = ''; task('clear'); }}, 'Use ' + host)));
    if (found.length === 1) { $('host').value = found[0]; $('host').dataset.set = '1'; }
  }
  $('software-state').textContent = soft.version ? soft.version + (soft.free_mb != null ? ' · ' + soft.free_mb + ' MB free' : '') + (soft.update ? ' · ' + soft.update + ' is ready' : '') : 'Check what your machine has, and whether something newer is out.';
  $('update').hidden = !soft.update; $('look').classList.toggle('primary', !soft.update);
  $('kit-state').textContent = soft.can_install ? 'Ready · Build 145 bundled files · beta-0.3.0 · works offline' : 'Bundled setup files could not be verified. No installation will run.';
  const checked = job?.kind === 'check' && !job.running && job.ok && job.found?.[0] === $('host').value.trim();
  if (checked) setupHost = job.found[0];
  const ready = !!setupHost && setupHost === $('host').value.trim();
  const detected = tasks.compatibility;
  $('check-state').textContent = ready && detected ? '✓ Display 1.1.1-70 · Controller ' + detected.mcu + ' · ' + detected.factory + ' V machine · ' + detected.volts + ' V / ' + detected.hz + ' Hz' : '';
  $('install').disabled = off || !ready || !soft.can_install;
}
let setupHost = '';
const hostNow = () => $('host').value.trim();
$('find').onclick = () => task('find');
$('pair').onclick = () => task('pair', {host: hostNow()});
$('look').onclick = () => task('look');
$('update').onclick = () => ask('Update the machine to ' + state.tasks.software.update + '?', 'Leave the machine on and idle. If the new version does not pass its own checks, the machine goes back to the one it has.', 'Update', () => task('update'));
$('remove').onclick = () => {
  const clean = el('input', {type: 'checkbox', id: 'remove-clean'});
  const saved = state.tasks?.removal_pending;
  open(saved ? 'Resume removal' : 'Remove Companion from the machine?', el('p', {}, 'A verified private recovery backup is saved first in /data/shots/machine-recovery/. Removal restores stock startup, then asks for two manual restarts. Your Home Assistant shots, recipes and backups stay here.'),
    !saved && el('label', {class: 'inline'}, clean, 'Also remove machine recovery and forget this App’s pairing. Leave off for an easy reinstall.'),
    el('div', {class: 'row gap-top'}, el('button', {class: 'danger', onclick: () => { close(); task('remove', {confirm: 'remove', clean: saved ? state.tasks.removal_clean : clean.checked}); }}, saved ? 'Resume' : 'Remove'), cancel()));
};
$('check').onclick = () => { setupHost = ''; task('check', {host: hostNow()}); };
$('host').oninput = () => { setupHost = ''; render(); };
function installWarning() {
  const warning = state.tasks?.install_warning;
  if (!warning || !setupHost) return;
  const tick = el('input', {type: 'checkbox', id: 'install-accept'});
  const install = el('button', {class: 'primary', disabled: true, onclick: () => { if (!tick.checked) return; close(); task('install', {host: setupHost, accept_risk: true}); }}, 'Install');
  tick.onchange = () => { install.disabled = !tick.checked; };
  open(warning.title, el('div', {class: 'install-warning'}, warning.text), el('label', {class: 'inline'}, tick, warning.accept), el('div', {class: 'row gap-top'}, install, cancel()));
}
$('install').onclick = installWarning;
$('kit-choose').onclick = () => $('kit-file').click();
$('kit-file').onchange = async event => {
  const file = event.target.files[0]; event.target.value = ''; if (!file || busy) return;
  busy = true; render();
  try { await upload(file, part => { $('kit-state').textContent = 'Copying… ' + part + '%'; }); const r = await send('software', undefined, 60000); message('Checked and genuine: ' + r.version, true); }
  catch (error) { message(error.message); }
  finally { busy = false; refreshNow(); }
};
$('task-close').onclick = async () => { try { await send('task/clear'); } catch { /* Shown again on the next look. */ } refreshNow(); };
$('change-check').onclick = () => task('result');
$('change-done').onclick = () => ask('Did you check the machine?', 'Compare its temperature, yield, dose and pre-infusion with what you want. Then you can put a recipe on it again.', 'Yes, I checked', () => task('checked'));
function applyRecipe(recipe) {
  const mode = recipe.preinfusion_mode, rows = [['Temperature', plain(recipe.brew_c) + ' °C'], ['Yield', plain(recipe.yield_g) + ' g'], ['Dose', plain(recipe.dose_g) + ' g'], ['Pre-infusion', mode === 'on' ? 'On' : mode === 'off' ? 'Off' : 'Left as it is']];
  open('Put ' + recipe.name + ' on the machine?', el('div', {class: 'plan'}, ...rows.map(([name, value]) => el('div', {}, el('span', {}, name), el('strong', {}, value)))), el('p', {class: 'muted'}, 'Leave the machine idle on its Home screen. It changes one setting at a time and checks each one, so this can take a few minutes. It never grinds or brews. Set the grinder to ' + recipe.grind + ' by hand.'), el('div', {class: 'row gap-top'}, el('button', {class: 'primary', onclick: () => { close(); task('apply', {id: recipe.id}); }}, 'Put on machine'), cancel()));
}

// Import -------------------------------------------------------------------------------
$('import-choose').onclick = () => $('import-file').click();
$('import-file').onchange = async event => {
  const file = event.target.files[0], result = $('import-result'); event.target.value = ''; if (!file || busy) return;
  busy = true; render();
  try {
    await upload(file, part => { result.textContent = 'Copying… ' + part + '%'; });
    result.textContent = 'Sorting it out…';
    const r = await send('import', undefined, 300000), got = [many(r.shots, 'new shot'), many(r.recipes, 'new recipe'), many(r.notes, 'shot') + ' with notes or a favourite', r.care ? 'your Care history' : ''].filter(Boolean);
    result.textContent = 'Done. Brought in ' + got.join(', ') + '.' + (r.known ? ' ' + many(r.known, 'shot') + ' were already here.' : '') + (r.skipped ? ' ' + many(r.skipped, 'shot') + ' could not be read and were skipped.' : '') + (r.problems.length ? ' Left out because it could not be read: ' + r.problems.join(', ') + '.' : '');
    stamp = ''; await load(); care = await read('care'); renderCare();
  } catch (error) { result.textContent = 'Nothing finished importing: ' + error.message; }
  finally { busy = false; render(); }
};

// Buttons and refresh --------------------------------------------------------------------
$('start').onclick = async () => { if (await act('start')) refreshNow(); };
$('disconnect').onclick = async () => { if (await act('disconnect')) refreshNow(); };
$('stay').onchange = async event => { const on = event.target.checked; if (await act('stay', {on}, on ? 'Staying connected. Turn this off before you use Companion on your phone.' : 'Your phone can connect again.')) state.stay = on; refreshNow(); };
$('compare').onclick = () => compare(); $('detail-compare').onclick = () => compare(current.id); $('first-shot').onchange = drawCompare; $('second-shot').onchange = drawCompare;
$('shot-filter').children[0].onclick = () => { onlyFavourites = false; renderShots(); }; $('shot-filter').children[1].onclick = () => { onlyFavourites = true; renderShots(); };
$('more-shots').onclick = () => { shotLimit += 60; renderShots(); };
$('favourite').onclick = () => saveReview({favourite: !current.favourite});
$('review-form').onsubmit = event => { event.preventDefault(); saveReview(); };
$('shot-delete').onclick = () => ask('Delete this shot?', 'This cannot be undone. Your totals stay as they are.', 'Delete', async () => { if (await act('shot-delete', {id: current.id})) { await load(); show('shots'); message('Shot deleted', true); } });
$('show-token').onclick = () => { const box = $('integration-token'), hide = box.type === 'text'; box.type = hide ? 'password' : 'text'; $('show-token').textContent = hide ? 'Show token' : 'Hide token'; };

async function load() {
  [shots, catalog] = await Promise.all([read('shots'), read('recipes')]);
  renderRecipes(); renderShots(); render();
}
let timer, careAt = 0;
async function refresh() {
  clearTimeout(timer);
  try {
    const before = state; state = await read('state'); online = true;
    const mark = state.count + '|' + state.last_saved;
    if (mark !== stamp) { stamp = mark; await load(); care = await read('care'); renderCare(); }
    if (before.tasks?.job?.running && !state.tasks?.job?.running) await load();
    if ((view === 'care' || (view === 'live' && state.warming != null)) && state.recording && Date.now() - careAt > (heatZero === null ? 5000 : 2000) && !$('dialog').open) { careAt = Date.now(); care = await read('care'); renderCare(); }
  } catch { online = false; }
  render(); timer = setTimeout(refresh, document.hidden ? 5000 : state.recording || state.tasks?.job?.running ? 500 : 1500);
}
const refreshNow = () => refresh();
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
new ResizeObserver(() => { render(); drawShot(); if (view === 'shots') drawDialing(); if (view === 'comparison') drawCompare(); }).observe(document.querySelector('main'));
show('live');
requestAnimationFrame(frame);
document.fonts?.ready.then(() => { render(); drawShot(); });
read('connection').then(data => {
  connection = data; $('integration-url').value = data.api_url; $('integration-token').value = data.api_token;
}).catch(() => {}).finally(async () => { await refresh(); if (connection?.can_pair && state.paired === false && view === 'live') show('settings'); });
