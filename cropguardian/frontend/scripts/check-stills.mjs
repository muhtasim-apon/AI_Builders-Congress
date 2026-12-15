// Stills manifest gate (spec 15.12 "stills reuse", 20 Phase 2 "stills manifest current").
// The hero is the licensed field photo/video (LivingEarth.tsx). Every /media/* file the source
// references is pinned by SHA-256 in stills-manifest.json, together with the hero's source hash:
// a missing, changed or unreferenced still, or a hero change without a refreshed manifest, fails.
// After checking the stills by eye: `node scripts/check-stills.mjs --write`.
import { createHash } from 'node:crypto'
import { existsSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs'
import { join, relative, resolve } from 'node:path'

const root = process.cwd()
const MANIFEST = resolve(root, 'stills-manifest.json')
const SCENE = 'src/components/app/LivingEarth.tsx'
const sha = (p) => createHash('sha256').update(readFileSync(p)).digest('hex')

function sources(dir) {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) return sources(p)
    return /\.(tsx?|css|html)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [p] : []
  })
}

const referenced = new Set()
for (const file of [...sources(resolve(root, 'src')), resolve(root, 'index.html')]) {
  for (const m of readFileSync(file, 'utf8').matchAll(
    /\/media\/([\w.-]+\.(?:webp|jpg|png|mp4|webm))/g,
  ))
    referenced.add(m[1])
}

const current = {
  scene: { file: SCENE, sha256: sha(resolve(root, SCENE)) },
  stills: Object.fromEntries(
    [...referenced].sort().map((name) => {
      const p = resolve(root, 'public', 'media', name)
      return [name, existsSync(p) ? sha(p) : null]
    }),
  ),
}

if (process.argv.includes('--write')) {
  const missing = Object.entries(current.stills).filter(([, h]) => !h)
  if (missing.length) {
    console.error(`stills FAILED: referenced but missing: ${missing.map(([n]) => n).join(', ')}`)
    process.exit(1)
  }
  writeFileSync(MANIFEST, JSON.stringify(current, null, 2) + '\n')
  console.log(`wrote ${relative(root, MANIFEST)} (${Object.keys(current.stills).length} stills)`)
  process.exit(0)
}

if (!existsSync(MANIFEST)) {
  console.error('stills FAILED: stills-manifest.json missing (check the stills, then --write)')
  process.exit(1)
}
const pinned = JSON.parse(readFileSync(MANIFEST, 'utf8'))
const problems = []
if (pinned.scene?.sha256 !== current.scene.sha256)
  problems.push(`${SCENE} changed since the stills were checked`)
for (const [name, hash] of Object.entries(current.stills)) {
  if (!hash) problems.push(`${name}: referenced but missing from public/media`)
  else if (pinned.stills?.[name] !== hash) problems.push(`${name}: not in the manifest or changed`)
}
for (const name of Object.keys(pinned.stills ?? {}))
  if (!(name in current.stills)) problems.push(`${name}: in the manifest but no longer used`)

for (const p of problems) console.error(`FAIL ${p}`)
console.log(problems.length ? 'stills FAILED' : `stills ok (${referenced.size} files)`)
process.exit(problems.length ? 1 : 0)
