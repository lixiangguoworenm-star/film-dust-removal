export const meta = {
  name: 'dust-review',
  description: 'Opus reviewers judge candidate dust specks on film scans: first pass, then a protective second opinion on sheets with dust calls',
  phases: [
    { title: 'Judge', detail: 'first reviewer classifies every candidate', model: 'opus' },
    { title: 'Skeptic', detail: 'second reviewer re-checks sheets where dust was called', model: 'opus' },
  ],
}
// EXAMPLE: before using it, point DIR at <project>/sheets, rewrite SCENES (one line per image letter) and pass args.counts = {letter: sheet count}
const DIR = '/path/to/project/sheets'
const SCHEMA = { type: 'object', properties: { verdicts: { type: 'array', items: { type: 'object', properties: { id: { type: 'string' }, verdict: { type: 'string', enum: ['dust', 'real', 'unsure'] } }, required: ['id', 'verdict'] } } }, required: ['verdicts'] }
const SCENES = {
  A: '<one line for image A: what the scene shows, and which real thin or bright things are in it (masts, wires, lamps, glints on water, birds, people)>',
  B: '<one line for image B>',
  C: '<one line for image C>',
  D: '<one line for image D>',
}
const COMMON = (p) => `You are reviewing candidate defects found by an automatic detector on a high-resolution scan of a 6x17 colour negative (already inverted to a positive, about 21000x7000 px). The scene: ${SCENES[p]} Film grain is visible at this magnification.

Each contact sheet is a JPEG with up to 12 cells in a 3-column grid. Every cell has a yellow id at its top-left (for example ${p}012-07) and two views of the SAME candidate:
- LEFT: an 80x80 pixel neighbourhood enlarged 4x (smoothly interpolated). Four red tick marks point at the candidate, which sits at the exact centre.
- RIGHT: the central 20x20 pixels enlarged 16x with no interpolation, so every block is one original pixel.

Classify the object at the centre of each cell:
- "dust": a film/scanner defect lying on top of the image: dust speck, fibre, hair, scratch, tick mark. Typical signs: white or very light and neutral in colour (no coloured fringe); pixel-sharp edges (bright core to background within about 1 pixel, much sharper than any real edge nearby); odd shapes such as a hook, V, ring, comma, short straight tick, thin sharp line or a single isolated bright pixel; clearly brighter than everything around it; it ignores the scene (does not belong to the surface it sits on).
- "real": genuine scene content: a window, lamp or light, a reflection or specular glint, a boat or building detail, a leaf, flower, grass or water highlight, a pebble, part of an edge or of a repeating pattern. Typical signs: soft, blurred edges (the lens blurs real detail over 3 or more pixels); coloured fringes, especially a yellow side and a blue or cyan side (lens chromatic aberration, which dust can never have); same colour family as neighbouring texture; it continues or repeats a structure visible in the left view (for example one of many similar windows or lights).
- "unsure": you cannot tell.

Work method: open every sheet listed below with the Read tool (one Read per file), look at every cell, and return one verdict for every cell id on those sheets. Do not skip cells, do not invent ids, do not write files.`
const LENS = {
  A: `Your role: film-restoration specialist. Commit to "dust" or "real" whenever the evidence is reasonably clear; use "unsure" only when the views genuinely do not let you decide.`,
  B: `Your role: safeguard against damaging the photograph. Anything you call "dust" will be erased and painted over, so say "dust" only when you are confident it is a defect lying on top of the image. If it could plausibly be real scene content answer "real"; if you cannot tell answer "unsure". Be especially protective of anything soft, coloured, repeating, or sitting on a building, boat or person.`,
}
const prompt = (lens, p, sheets) => `${COMMON(p)}\n\n${LENS[lens]}\n\nSheets to review (${sheets.length} files):\n${sheets.map(s => `${DIR}/${s}.jpg`).join('\n')}`
const compact = r => (r && r.verdicts) ? r.verdicts.map(v => `${v.id}:${v.verdict[0]}`).join(',') : ''
const batches = []
for (const [p, n] of Object.entries(args.counts)) {
  const ids = Array.from({ length: n }, (_, i) => `${p}${String(i + 1).padStart(3, '0')}`)
  for (let i = 0; i < ids.length; i += 8) batches.push({ p, sheets: ids.slice(i, i + 8) })
}
const results = await pipeline(batches,
  (b, _o, i) => agent(prompt('A', b.p, b.sheets), { label: `judge-${b.p}-${i}`, phase: 'Judge', schema: SCHEMA, model: 'opus' }).then(r => ({ b, a: compact(r) })),
  (r, _o, i) => {
    const dustSheets = [...new Set(r.a.split(',').filter(s => s.endsWith(':d')).map(s => s.split('-')[0]))]
    if (!dustSheets.length) return { p: r.b.p, a: r.a, b: '' }
    return agent(prompt('B', r.b.p, dustSheets), { label: `skeptic-${r.b.p}-${i}`, phase: 'Skeptic', schema: SCHEMA, model: 'opus' }).then(x => ({ p: r.b.p, a: r.a, b: compact(x) }))
  })
const ok = results.filter(Boolean)
log(`${ok.length}/${batches.length} batches returned`)
return ok
