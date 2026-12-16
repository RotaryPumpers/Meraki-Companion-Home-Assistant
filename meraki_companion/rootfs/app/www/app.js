'use strict';
const $ = id => document.getElementById(id);
const SVG = 'http://www.w3.org/2000/svg';
const still = matchMedia('(prefers-reduced-motion: reduce)');
let state = {samples: [], live: {}}, online = false, busy = false, view = 'home';
let shots = [], catalog = {recipes: [], bags: [], selected: null}, care = null;
let homeIndex = 0, current = null, shown = null, shotLimit = 30, stamp = '', connection = null;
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
async function read(path) {
  const response = await fetch('./' + path, {cache: 'no-store', signal: AbortSignal.timeout(15000)});
  if (!response.ok) throw Error('Could not load your saved data.');
  return response.json();
}
async function send(name, body, timeout = 15000) {
  const raw = body === undefined || body instanceof Blob;
  const response = await fetch('./' + name, {method: 'POST', headers: {'X-Meraki-Action': name}, body: raw ? body : JSON.stringify(body), signal: AbortSignal.timeout(timeout)});
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw Error(data.error || 'That could not be done right now.');
  return data;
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
  for (const button of document.querySelectorAll('nav button')) button.classList.toggle('active', button.dataset.view === tab);
  message(''); scrollTo(0, 0);
  if (name === 'care') loadCare(); else render();
}
document.querySelectorAll('[data-view]').forEach(b => b.onclick = () => show(b.dataset.view));
function stats(parent, items) {
  parent.replaceChildren(...items.filter(Boolean).map(([name, value, color]) => {
    const box = el('div', {class: 'stat'}, el('span', {}, name), el('strong', {}, value));
    if (color) box.style.setProperty('--c', color);
    return box;
  }));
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
function chart(id, lines, {target = null, unit = ' g', low = 0, floor = 10, step = 10, seconds = 10, times = true, empty = 'Your shot curve will appear here'} = {}) {
  const canvas = $(id), width = canvas.clientWidth, height = canvas.clientHeight;
  if (width < 80) return;
  const dpr = devicePixelRatio || 1;
  canvas.width = width * dpr; canvas.height = height * dpr;
  const ctx = canvas.getContext('2d'); ctx.scale(dpr, dpr);
  const points = lines.flatMap(l => l.rows.filter(r => Number.isFinite(r[1])));
  const end = Math.max(seconds, ...points.map(r => r[0]));
  const high = Math.max(floor, Math.ceil(Math.max(target || 0, ...points.map(r => r[1])) / step) * step);
  const left = 50, right = width - 10, top = 12, bottom = height - (times ? 24 : 8);
  const x = t => left + (right - left) * t / end, y = v => bottom - (bottom - top) * (Math.max(low, v) - low) / (high - low);
  ctx.font = '12px system-ui'; ctx.fillStyle = '#4f6258'; ctx.strokeStyle = '#dbe4de'; ctx.textAlign = 'right';
  for (let i = 0; i < 3; i++) {
    const value = low + (high - low) * i / 2;
    ctx.fillText((step < 5 ? value.toFixed(1) : Math.round(value)) + unit, left - 6, y(value) + 4);
    ctx.beginPath(); ctx.moveTo(left, y(value)); ctx.lineTo(right, y(value)); ctx.stroke();
  }
  for (let i = 0; times && i < 4; i++) {
    ctx.textAlign = i === 3 ? 'right' : i ? 'center' : 'left';
    const t = end * i / 3;
    ctx.fillText(Math.round(t) + ' s', x(t), height - 6);
  }
  if (target) { ctx.strokeStyle = '#206951'; ctx.setLineDash([5, 5]); ctx.beginPath(); ctx.moveTo(left, y(target)); ctx.lineTo(right, y(target)); ctx.stroke(); ctx.setLineDash([]); }
  ctx.lineJoin = ctx.lineCap = 'round';
  for (const line of lines) {
    const path = new Path2D(); let previous = null, start = null;
    // A line on its own gets a light fill below it.
    const fill = () => {
      if (lines.length > 1 || !start || previous === start) return;
      const area = new Path2D(run); area.lineTo(x(previous[0]), bottom); area.lineTo(x(start[0]), bottom); area.closePath();
      ctx.globalAlpha = .12; ctx.fillStyle = line.color; ctx.fill(area); ctx.globalAlpha = 1;
    };
    let run = new Path2D();
    for (const row of line.rows) {
      if (!Number.isFinite(row[1])) { fill(); previous = start = null; continue; }
      if (!previous || row.gap || (line.gap && row[0] - previous[0] > line.gap)) {
        fill(); start = row; run = new Path2D(); run.moveTo(x(row[0]), y(row[1])); path.moveTo(x(row[0]), y(row[1]));
      } else { run.lineTo(x(row[0]), y(row[1])); path.lineTo(x(row[0]), y(row[1])); }
      previous = row;
    }
    fill();
    ctx.strokeStyle = line.color; ctx.lineWidth = 2.5; ctx.setLineDash(line.dash || []); ctx.stroke(path); ctx.setLineDash([]);
    const last = line.rows.findLast(r => Number.isFinite(r[1]));
    if (last) { ctx.fillStyle = line.color; ctx.beginPath(); ctx.arc(x(last[0]), y(last[1]), 3.5, 0, 7); ctx.fill(); }
  }
  if (!points.length) {
    ctx.textAlign = 'center'; const middle = (left + right) / 2, half = ctx.measureText(empty).width / 2 + 8;
    ctx.fillStyle = '#fff'; ctx.fillRect(middle - half, (top + bottom) / 2 - 10, half * 2, 20); ctx.fillStyle = '#4f6258'; ctx.fillText(empty, (left + right) / 2, (top + bottom) / 2 + 4); }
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
const COPPER = '#b0591a', GREY = '#56636b';
const weightLine = (rows, color = COPPER) => ({rows: rows || [], color, gap: 3.5});
const flowOptions = {unit: ' g/s', floor: 2, step: 1, empty: 'Cup flow will appear here'};

// The two animations --------------------------------------------------------------
const RING = 2 * Math.PI * 114;
$('scene').innerHTML = `<svg viewBox="0 0 260 260" role="img" aria-label="Progress toward the target">
<circle cx="130" cy="130" r="114" fill="none" stroke="#e0e9e2" stroke-width="12"/><circle id="ring" cx="130" cy="130" r="114" fill="none" stroke="#206951" stroke-width="12" stroke-linecap="round" transform="rotate(-90 130 130)" stroke-dasharray="0 ${RING}"/>
<g id="grind-scene"><path d="M104 44h52l-9 24h-34z" fill="#4f6258"/><rect x="119" y="68" width="22" height="9" rx="2" fill="#34463d"/><g id="dust"></g>
<clipPath id="dose-clip"><path d="M88 138h84l-7 66q-1 6-7 6h-56q-6 0-7-6z"/></clipPath><path d="M88 138h84l-7 66q-1 6-7 6h-56q-6 0-7-6z" fill="#dfe5e1"/><path id="pile" fill="#6b4226" clip-path="url(#dose-clip)"/><path d="M88 138h84l-7 66q-1 6-7 6h-56q-6 0-7-6z" fill="none" stroke="#7d8f85" stroke-width="3"/><rect x="82" y="133" width="96" height="7" rx="3" fill="#7d8f85"/></g>
<g id="brew-scene"><rect x="84" y="38" width="92" height="17" rx="5" fill="#4f6258"/><rect x="36" y="59" width="58" height="11" rx="5.5" fill="#34463d"/><path d="M92 55h76v17q0 6-6 6H98q-6 0-6-6z" fill="#7d8f85"/><path d="M92 55h76v5H92z" fill="#5f7168"/><ellipse cx="130" cy="78" rx="31" ry="4" fill="#3a2113"/>
<path id="cone" fill="#8a4b1f"/><path id="stream" fill="none" stroke="#8a4b1f" stroke-linecap="round"/>
<clipPath id="cup-clip"><path d="M90 144h80q0 52-26 60h-28q-26-8-26-60z"/></clipPath><path d="M90 144h80q0 52-26 60h-28q-26-8-26-60z" fill="#fbfaf7"/><g clip-path="url(#cup-clip)"><rect id="espresso" x="80" width="100" height="80" fill="#4a2713"/><rect id="crema" x="80" width="100" height="6" fill="#c98a45"/></g><path d="M90 144h80q0 52-26 60h-28q-26-8-26-60z" fill="none" stroke="#b5c4ba" stroke-width="3"/><path d="M168 154q24-2 20 18t-30 16" fill="none" stroke="#b5c4ba" stroke-width="6"/><ellipse cx="130" cy="210" rx="54" ry="5" fill="#d5dfd8"/></g></svg>`;
const bits = Array.from({length: 26}, (_, i) => {
  const node = document.createElementNS(SVG, 'circle');
  node.setAttribute('r', 1.4 + i % 3 * .7); node.setAttribute('fill', i % 2 ? '#6b4226' : '#8a5a36'); $('dust').append(node);
  return {node, offset: i / 26, x: i * 37 % 17 - 8};
});
const scene = {kind: 'brew', goal: 0, part: 0, running: false, value: null, amount: 0};
function liveScene() {
  const live = state.live || {}, phase = state.recording ? state.phase : null, last = state.last_shot;
  const grind = ['grinding', 'ground'].includes(phase);
  const brewing = ['taring', 'brewing', 'settling'].includes(phase);
  let amount = 0, target = null, sub = '';
  if (grind) {
    amount = live.dose; target = live.dose_target;
    sub = phase === 'grinding' ? 'Grinding · target ' + num(target, ' g') : Number.isFinite(amount) ? 'Ground and ready to brew' : 'Grind finished. The cup moved before the dose settled';
  } else if (brewing) {
    amount = phase === 'taring' ? 0 : live.weight; target = live.yield_target;
    const waiting = phase === 'taring' || (phase === 'brewing' && amount < .3);
    sub = waiting ? 'Waiting for the first drops' : phase === 'brewing' ? 'Brewing · target ' + num(target, ' g') : 'Final drips';
  } else if (state.status === 'Shot saved' && last) {
    amount = last.settled_yield; target = last.yield_target || amount;
    sub = 'Shot saved · ' + num(last.stop_elapsed, ' s');
  } else sub = state.recording ? state.status : state.paired === false ? 'Pair your machine in Settings first' : 'Press Start recording, then grind and brew as usual';
  const kind = grind ? 'grind' : brewing || amount ? 'brew' : phase ? 'grind' : 'brew';
  if (kind !== scene.kind) scene.part = 0;
  scene.kind = kind;
  scene.goal = target > 0 && amount > 0 ? Math.min(1, amount / target) : 0;
  scene.running = phase === 'grinding' || (phase === 'brewing' && amount >= .3);
  $('live-value').textContent = grind || brewing || amount ? num(Math.max(0, amount), ' g') : '';
  $('live-sub').textContent = sub;
}
let lastFrame = 0;
function frame(now) {
  requestAnimationFrame(frame);
  if (view !== 'live') return;
  const ease = still.matches ? 1 : 1 - Math.exp(-Math.min(100, now - lastFrame) / 260); lastFrame = now;
  scene.part += (scene.goal - scene.part) * ease;
  const p = scene.part, move = scene.running && !still.matches;
  $('ring').setAttribute('stroke-dasharray', `${RING * p} ${RING}`); $('ring').style.opacity = p < .004 ? 0 : 1;
  $('grind-scene').style.display = scene.kind === 'grind' ? '' : 'none'; $('brew-scene').style.display = scene.kind === 'brew' ? '' : 'none';
  if (scene.kind === 'grind') {
    const top = 212 - 60 * p, peak = p < .005 ? 0 : 10 * Math.min(1, p * 4);
    $('pile').setAttribute('d', p < .005 ? '' : `M80 214V${top + peak}Q130 ${top - peak} 180 ${top + peak}V214z`);
    for (const b of bits) {
      const q = (now / 520 + b.offset) % 1;
      b.node.setAttribute('cx', 130 + b.x * (.5 + q * .8)); b.node.setAttribute('cy', 78 + (top - 80) * q * q); b.node.style.display = move ? '' : 'none';
    }
  } else {
    const y = 204 - 50 * p, sway = move ? Math.sin(now / 190) * 1.2 : 0;
    $('espresso').setAttribute('y', y); $('crema').setAttribute('y', y); $('crema').style.display = p > .02 ? '' : 'none';
    // A bottomless basket: the coffee gathers under the middle and falls as one stream.
    const shown = scene.running ? '' : 'none'; $('cone').style.display = shown; $('stream').style.display = shown;
    $('cone').setAttribute('d', `M106 79Q${124 + sway} 83 ${128 + sway} 99L${132 + sway} 99Q${136 + sway} 83 154 79Q130 84 106 79z`);
    $('stream').setAttribute('d', `M${130 + sway} 96Q${130 - sway} ${(96 + y) / 2} 130 ${y + 1}`); $('stream').setAttribute('stroke-width', 3.6 + (move ? Math.sin(now / 240) * .6 : 0));
  }
}
requestAnimationFrame(frame);

// Screens --------------------------------------------------------------------------
const recipeOf = shot => catalog.recipes.find(r => r.id === shot?.recipe?.id);
const shotName = shot => shot.recipe?.name || shot.bag?.name || 'Shot';
function render() {
  const live = state.live || {}, fresh = state.recording && state.age != null && state.age < 4;
  $('status').textContent = !online ? 'Connecting to the App' : state.paired === false ? 'Not paired yet' : state.recording || !/^(Shot saved|Disconnected)$/.test(state.status || '') ? state.status : 'Ready to record';
  const alert = !fresh ? '' : live.tank_missing ? 'The water tank is out.' : live.no_flow ? 'The machine reports no water flow.' : live.water_low ? 'The water tank is low.' : live.error ? 'The machine reports error E1 · 0x' + live.error.toString(16).toUpperCase().padStart(4, '0') + '.' : '';
  $('alert').textContent = alert; $('alert').hidden = !alert;
  const off = busy || !online || !!state.tasks?.job?.running;
  renderTask();
  if (view === 'home') renderHome();
  if (view === 'live') {
    liveScene();
    $('start').hidden = !!state.recording; $('start').disabled = off || state.paired === false;
    $('disconnect').hidden = !state.recording || state.stay; $('disconnect').disabled = off;
    $('stay').disabled = off || state.paired === false; $('stay').checked = !!state.stay;
    const rows = state.samples || [], grinding = ['grinding', 'ground'].includes(state.phase);
    chart('live-graph', [weightLine(rows)], {target: live.yield_target || state.last_shot?.yield_target});
    chart('flow-graph', [{rows: flow(rows, true), color: '#206951'}], flowOptions);
    stats($('live-stats'), [
      ['Time', num(grinding ? live.grind_elapsed : state.status === 'Shot saved' && state.last_shot ? state.last_shot.stop_elapsed : rows.at(-1)?.[0], ' s')],
      grinding ? ['Grind setting', String(live.grind_setting ?? '—')] : ['Cup flow', num(state.recording ? state.flow : null, ' g/s')],
      ['Brew boiler', fresh ? num(live.boiler, ' °C') : '—'], ['Group head', fresh ? num(live.group, ' °C') : '—'], ['Steam boiler', fresh ? num(live.steam, ' °C') : '—']]);
    renderLiveRecipe();
  }
  if (view === 'care') renderCareLive();
  if (view === 'settings') {
    $('pair-card').hidden = !connection; $('integration-info').hidden = !connection; $('pair-pick').hidden = !connection?.can_pair;
    $('import-choose').disabled = off;
    renderMachine(off);
    $('version').textContent = state.version ? 'Meraki Companion for Home Assistant ' + state.version : '';
  }
}
function renderLiveRecipe() {
  const recipe = catalog.recipes.find(r => r.id === catalog.selected), box = $('live-recipe'), key = JSON.stringify([canApply(), recipe, bagOf(recipe), shots.length, new Date().getDate()]);
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  const pick = el('button', {onclick: () => show('recipes')}, recipe ? 'Change' : 'Choose a recipe');
  if (!recipe) { box.replaceChildren(el('div', {}, el('div', {class: 'bar'}, el('p', {class: 'muted'}, 'No recipe chosen for the next shot'), pick))); return; }
  const facts = el('div', {class: 'facts'});
  facts.append(...recipeFacts(recipe).map(([name, value]) => el('div', {}, el('span', {}, name), el('strong', {}, value))));
  const info = el('div', {}, el('div', {class: 'bar'}, el('div', {}, el('h2', {}, recipe.name), el('p', {class: 'muted'}, beanName(bagOf(recipe)) || 'No bag set')), el('div', {class: 'row'}, canApply() && el('button', {class: 'primary', onclick: () => applyRecipe(recipe)}, 'Put on machine'), pick)), facts, el('p', {class: 'muted'}, beanLines(recipe).join(' · ')));
  if (recipe.notes) info.append(el('p', {class: 'muted pre notes'}, recipe.notes));
  box.replaceChildren(photo(recipe), info);
}
function renderHome() {
  const row = shots[homeIndex];
  $('home-title').textContent = homeIndex ? 'Earlier shot' : 'Last shot';
  $('home-caption').textContent = row ? shotName(row) + ' · ' + when(row.saved_at) : 'Your first shot will appear here.';
  $('newer').disabled = !homeIndex; $('older').disabled = homeIndex >= shots.length - 1;
  $('home-open').disabled = !row; $('home-compare').disabled = shots.length < 2;
  chart('home-graph', [{rows: row?.curve || [], color: COPPER}], {target: row?.recipe?.yield_g});
  stats($('home-stats'), [['Time', num(row?.elapsed, ' s')], ['In the cup', num(row?.weight, ' g')], ['Recipe dose', num(row?.recipe?.dose_g, ' g')]]);
  $('home-live-note').textContent = state.recording ? state.status : state.paired === false ? 'Pair your machine first' : 'Ready when you are';
  const next = catalog.recipes.find(r => r.id === catalog.selected), key = JSON.stringify(next || 0) + catalog.recipes.length;
  if ($('home-recipe').dataset.key !== key) {
    $('home-recipe').dataset.key = key;
    $('home-recipe').replaceChildren(photo(next), el('div', {}, el('span', {class: 'muted'}, next ? 'Next shot' : 'No recipe selected'), el('br'), el('strong', {}, next?.name || 'Choose a recipe'), el('br'), el('span', {class: 'muted'}, next ? beanName(bagOf(next)) : many(catalog.recipes.length, 'recipe') + ' saved')));
  }
  $('home-care').textContent = care ? backflushDue().short : '';
}
const recipeFacts = recipe => [['Dose', plain(recipe.dose_g) + ' g'], ['Yield', range(recipe.yield_g, recipe.yield_max_g, ' g')], ['Time', range(recipe.time_s, recipe.time_max_s, ' s')], ['Grind', String(recipe.grind)], ['Temperature', plain(recipe.brew_c) + ' °C'], ['Pre-infusion', {on: 'On', off: 'Off'}[recipe.preinfusion_mode] || 'Not set']];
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
  const bag = bagOf(recipe), info = el('div'), facts = el('div', {class: 'stats'}), beans = beanLines(recipe);
  stats(facts, recipeFacts(recipe));
  info.append(el('p', {class: 'muted'}, beanName(bag) || 'No bag set'), el('h2', {}, recipe.name), facts, el('h3', {}, 'Beans'));
  info.append(el('p', {class: 'muted pre'}, beans.join('\n')));
  if (recipe.notes) info.append(el('h3', {}, 'Notes'), el('p', {class: 'muted pre'}, recipe.notes));
  const chosen = catalog.selected === recipe.id, use = el('button', {}, chosen ? '✓ Labels your next shot' : 'Use for next shot');
  use.onclick = async () => { if (await act('recipe-select', {id: chosen ? null : recipe.id}, chosen ? 'No recipe selected' : 'Your next shot will be saved with ' + recipe.name + '.')) await load(); };
  info.append(el('div', {class: 'row gap-top'}, canApply() && el('button', {class: 'primary', onclick: () => applyRecipe(recipe)}, 'Put on machine'), use, el('button', {onclick: () => edit(recipe)}, 'Edit')));
  $('recipe-main').replaceChildren(el('div', {class: 'card featured'}, photo(recipe), info));
  if (rows.length > 1) for (const r of rows) {
    const card = el('button', {ariaPressed: r === recipe}, photo(r), el('div', {}, el('strong', {}, r.name), el('br'), el('span', {class: 'muted'}, plain(r.dose_g) + ' g → ' + range(r.yield_g, r.yield_max_g, ' g') + (r.id === catalog.selected ? ' · next' : ''))));
    card.onclick = () => { shown = r.id; message(''); renderRecipes(); $('recipe-main').scrollIntoView({block: 'nearest'}); };
    $('recipe-list').append(card);
  }
}
function spark(curve) {
  const node = document.createElementNS(SVG, 'svg'), path = document.createElementNS(SVG, 'path');
  const end = Math.max(1, curve.at(-1)?.[0] || 1), high = Math.max(1, ...curve.map(r => r[1]));
  node.setAttribute('viewBox', '0 0 84 44'); node.setAttribute('width', '84'); node.setAttribute('height', '44'); node.setAttribute('aria-hidden', 'true');
  path.setAttribute('d', curve.map((r, i) => (i ? 'L' : 'M') + (2 + 80 * r[0] / end).toFixed(1) + ' ' + (41 - 38 * Math.max(0, r[1]) / high).toFixed(1)).join(''));
  path.setAttribute('fill', 'none'); path.setAttribute('stroke', COPPER); path.setAttribute('stroke-width', '2'); path.setAttribute('stroke-linejoin', 'round'); node.append(path);
  return node;
}
function renderShots() {
  const rows = shots.filter(s => !$('only-favourites').checked || s.favourite);
  $('shot-list').replaceChildren(...rows.slice(0, shotLimit).map(s => {
    const card = el('button', {}, el('span', {}, el('strong', {}, (s.favourite ? '★ ' : '') + shotName(s)), el('span', {class: 'muted'}, num(s.weight, ' g') + ' in ' + num(s.elapsed, ' s')), el('span', {class: 'muted'}, when(s.saved_at))), spark(s.curve));
    card.onclick = () => openShot(s.id); return card;
  }));
  if (!rows.length) $('shot-list').append(el('p', {class: 'muted'}, shots.length ? 'No favourites yet.' : 'Your first shot will appear here.'));
  $('more-shots').hidden = rows.length <= shotLimit; $('compare').disabled = shots.length < 2;
}
async function openShot(id) {
  try { current = {id, ...await read('shots/' + encodeURIComponent(id))}; } catch (error) { message(error.message); return; }
  show('detail'); const s = current;
  $('detail-title').textContent = shotName(s);
  $('detail-caption').textContent = [longDay(s.start_utc || s.saved_at) + ', ' + new Date(s.start_utc || s.saved_at).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}), bagAge(s.bag), s.source === 'phone' ? 'from your phone' : '', s.tank_removed ? 'the tank was removed' : '', s.no_water_flow ? 'no water flow reported' : ''].filter(Boolean).join(' · ');
  const form = $('review-form').elements, known = recipeOf(s);
  form.recipe_id.replaceChildren(new Option(s.recipe && !known ? s.recipe.name + ' (as saved)' : 'No recipe', ''), ...catalog.recipes.map(r => new Option(r.name, r.id)));
  form.recipe_id.value = known?.id || ''; form.notes.value = s.notes || ''; form.rating.value = s.rating || 0;
  $('detail-image').href = './shots/' + encodeURIComponent(id) + '/image.png';
  drawShot();
}
function drawShot() {
  const s = current; if (!s || view !== 'detail') return;
  $('favourite').textContent = s.favourite ? '★ Favourite' : '☆ Favourite'; $('favourite').setAttribute('aria-pressed', !!s.favourite);
  chart('detail-graph', [weightLine(s.samples)], {target: s.recipe?.yield_g || s.yield_target});
  const stop = s.stop_elapsed ?? Infinity;
  chart('detail-flow', [{rows: flow(s.samples).filter(r => r[0] <= stop), color: '#206951'}], flowOptions);
  const dose = s.grind?.settled_dose_g ?? s.recipe?.dose_g ?? s.dose_target, cup = s.settled_yield;
  stats($('detail-stats'), [['Time', num(s.stop_elapsed, ' s')], ['In the cup', num(cup, ' g')], [s.grind?.settled_dose_g ? 'Dose, weighed' : 'Dose, target', num(dose, ' g')], ['Ratio', dose > 0 && cup > 0 ? '1 : ' + (cup / dose).toFixed(1) : '—'], ['Grind setting', String(s.grind_setting ?? s.recipe?.grind ?? '—')], ['Temperature setting', Number.isFinite(s.target) ? plain(s.target) + ' °C' : '—']]);
}
async function saveReview(extra = {}) {
  const form = $('review-form').elements, id = current.id;
  const body = {id, notes: form.notes.value, rating: Number(form.rating.value), favourite: !!current.favourite, recipe_id: form.recipe_id.value || null, ...extra};
  if (await act('review', body, 'Saved')) { await load(); await openShot(id); message('Saved', true); }
}
async function compare() {
  for (const id of ['first-shot', 'second-shot']) $(id).replaceChildren(...shots.map(s => new Option((s.favourite ? '★ ' : '') + shotName(s) + ' · ' + when(s.saved_at), s.id)));
  const first = view === 'home' ? homeIndex : 0;
  $('first-shot').value = shots[first].id; $('second-shot').value = shots[(first + 1) % shots.length].id;
  show('comparison'); drawCompare();
}
async function drawCompare() {
  try {
    const [a, b] = await Promise.all(['first-shot', 'second-shot'].map(id => read('shots/' + encodeURIComponent($(id).value))));
    chart('compare-graph', [weightLine(a.samples), weightLine(b.samples, GREY)]);
    stats($('compare-stats'), [['Copper', num(a.settled_yield, ' g') + ' in ' + num(a.stop_elapsed, ' s')], ['Grey', num(b.settled_yield, ' g') + ' in ' + num(b.stop_elapsed, ' s')]]);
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
  $('backflush-text').textContent = back ? 'Last done ' + ago(back.utc) + ' · ' + many(care.shots_since_backflush, 'shot') + ' since' : 'No backflush logged yet. Run the machine\'s own Backflush program, then mark it here.';
  $('backflush-bar').hidden = !back; $('backflush-bar').classList.toggle('due', due.part >= 1); $('backflush-bar').firstElementChild.style.width = due.part * 100 + '%'; $('backflush-due').textContent = due.due;
  $('descale-text').textContent = scale ? 'Last done ' + ago(scale.utc) + ' · ' + liters(care.water_since_descale) + ' of water logged since' : 'No descale logged yet. Follow Meraki\'s own instructions on the machine, then mark it here.';
  $('water-text').textContent = [WATER[p.water], p.product, p.hardness_ppm != null ? p.hardness_ppm + ' ppm' : p.hardness_dh != null ? p.hardness_dh + ' °dH' : ''].filter(Boolean).join(' · ') + (water ? '. Last batch ' + longDay(water.utc) + ', ' + liters(water.amount_l) : '. No water logged yet');
  stats($('care-totals'), [['Shots', String(t.shots)], ['Coffee ground', t.ground_g >= 1000 ? (t.ground_g / 1000).toFixed(2) + ' kg' : num(t.ground_g, ' g')], ['Backflushes', String(t.backflushes)], ['Descales', String(t.descales)], ['Water logged', liters(t.water_l)]]);
  $('care-previous').textContent = t.previous.map(m => 'Previous machine: ' + many(m.shots, 'shot') + ' until ' + longDay(m.until)).join('. ');
}
const HEAT = [['Brew boiler', 'boiler', '#206951'], ['Group head', 'group', COPPER], ['Steam boiler', 'steam', GREY]];
let heatZero = null, heatLast = 0;
function renderCareLive() {
  if (!care) return;
  const fresh = state.recording && state.age != null && state.age < 4, points = care.heat.points, last = points.at(-1);
  stats($('heat-now'), HEAT.map(([name, key, color], i) => [name, fresh ? num(state.live[key], ' °C') : last ? num(last[i + 1], ' °C') : '—', color]));
  const lines = HEAT.map(([, , color], i) => ({color, dash: [[], [], [7, 9]][i], rows: points.map(p => Object.assign([p[0], p[i + 1]], {gap: p[4]}))}));
  chart('heat-graph', lines, {unit: '°', low: 20, floor: 100, seconds: 60, times: false, empty: 'Turn on Stay connected before you switch the machine on'});
  const warming = fresh && last && !care.heat.utc && !care.heat.ready && !care.heat.asleep;
  // Readings are stored every two seconds. The count runs on in between.
  if (!warming) heatZero = null;
  else if (heatZero === null || Date.now() / 1000 - last[0] < heatZero || last[0] < heatLast) heatZero = Date.now() / 1000 - last[0];
  heatLast = last ? last[0] : 0;
  $('heat-count').textContent = last ? Math.round(warming ? Date.now() / 1000 - heatZero : last[0]) + ' s' : '';
  $('heat-tag').textContent = !last ? '' : care.heat.utc ? 'Ready · ' + when(care.heat.utc) : warming ? 'Warming up' : 'Ready was not seen';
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
  $('software-card').hidden = !tasks || !paired; $('setup-card').hidden = !tasks || !connection?.can_pair; $('startup-backup').hidden = !soft.backup;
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
  $('kit-state').textContent = soft.can_install ? 'Ready: ' + soft.package : soft.package ? soft.package + ' can update a machine, but not set one up.' : 'Pick the Meraki machine setup file, or leave this and Check this machine looks for it online.';
  const checked = job?.kind === 'check' && !job.running && job.ok && job.found?.[0] === $('host').value.trim();
  if (checked) setupHost = job.found[0];
  const ready = !!setupHost && setupHost === $('host').value.trim();
  $('check-state').textContent = ready ? '✓ Can be set up' : '';
  $('install').disabled = off || !ready || !soft.can_install || !$('tick-label').checked || !$('tick-board').checked;
}
let setupHost = '';
const hostNow = () => $('host').value.trim();
$('find').onclick = () => task('find');
$('pair').onclick = () => task('pair', {host: hostNow()});
$('look').onclick = () => task('look');
$('update').onclick = () => ask('Update the machine to ' + state.tasks.software.update + '?', 'Leave the machine on and idle. If the new version does not pass its own checks, the machine goes back to the one it has.', 'Update', () => task('update'));
$('remove').onclick = () => ask('Remove Companion from the machine?', 'This puts the stock startup back and removes Companion\'s files from the machine. Your phone and Home Assistant can no longer connect to it. Your shots, recipes and Care stay here.', 'Continue', () => ask('Are you sure?', 'The machine goes back to stock. To use Companion again, you would set it up from the start.', 'Remove', () => task('remove', {confirm: 'remove'})));
$('check').onclick = () => { setupHost = ''; task('check', {host: hostNow()}); };
$('tick-label').onchange = $('tick-board').onchange = $('host').oninput = () => render();
$('install').onclick = () => ask('Set up this machine?', 'Companion will be put on the machine at ' + setupHost + '. Leave it on and idle. If a step does not check out, setup stops and puts stock startup back.', 'Set it up', () => task('install', {host: setupHost, label: $('tick-label').checked, board: $('tick-board').checked}));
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
    stamp = ''; homeIndex = 0; await load(); care = await read('care'); renderCare();
  } catch (error) { result.textContent = 'Nothing finished importing: ' + error.message; }
  finally { busy = false; render(); }
};

// Buttons and refresh --------------------------------------------------------------------
$('start').onclick = async () => { if (await act('start')) refreshNow(); };
$('disconnect').onclick = async () => { if (await act('disconnect')) refreshNow(); };
$('stay').onchange = async event => { const on = event.target.checked; if (await act('stay', {on}, on ? 'Staying connected. Turn this off before you use Companion on your phone.' : 'Your phone can connect again.')) state.stay = on; refreshNow(); };
$('newer').onclick = () => { homeIndex--; render(); }; $('older').onclick = () => { homeIndex++; render(); };
$('home-open').onclick = () => openShot(shots[homeIndex].id);
$('home-compare').onclick = compare; $('compare').onclick = compare; $('first-shot').onchange = drawCompare; $('second-shot').onchange = drawCompare;
$('only-favourites').onchange = renderShots; $('more-shots').onclick = () => { shotLimit += 60; renderShots(); };
$('favourite').onclick = () => saveReview({favourite: !current.favourite});
$('review-form').onsubmit = event => { event.preventDefault(); saveReview(); };
$('shot-delete').onclick = () => ask('Delete this shot?', 'This cannot be undone. Your totals stay as they are.', 'Delete', async () => { if (await act('shot-delete', {id: current.id})) { homeIndex = 0; await load(); show('shots'); message('Shot deleted', true); } });
$('show-token').onclick = () => { const box = $('integration-token'), hide = box.type === 'text'; box.type = hide ? 'password' : 'text'; $('show-token').textContent = hide ? 'Show token' : 'Hide token'; };

async function load() {
  [shots, catalog] = await Promise.all([read('shots'), read('recipes')]);
  homeIndex = Math.min(homeIndex, Math.max(0, shots.length - 1));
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
    if (before.last_saved !== undefined && state.last_saved && before.last_saved !== state.last_saved) homeIndex = 0;
    if (view === 'care' && state.recording && Date.now() - careAt > (heatZero === null ? 5000 : 2000) && !$('dialog').open) { careAt = Date.now(); care = await read('care'); renderCare(); }
  } catch { online = false; }
  render(); timer = setTimeout(refresh, document.hidden ? 5000 : state.recording || state.tasks?.job?.running ? 500 : 1500);
}
const refreshNow = () => refresh();
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
new ResizeObserver(() => { render(); drawShot(); }).observe(document.querySelector('main'));
show('home');
read('connection').then(data => {
  connection = data; $('integration-url').value = data.api_url; $('integration-token').value = data.api_token;
}).catch(() => {}).finally(async () => { await refresh(); if (connection?.can_pair && state.paired === false && view === 'home') show('settings'); });
