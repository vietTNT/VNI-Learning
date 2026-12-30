import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { findForbiddenClientSecretMarkers } from '../src/lib/envSecurity.js'

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const distDirectory = path.join(projectRoot, 'dist')
const violations = []

function inspectDirectory(directory) {
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const entryPath = path.join(directory, entry.name)
    if (entry.isDirectory()) {
      inspectDirectory(entryPath)
      continue
    }

    const markers = findForbiddenClientSecretMarkers(fs.readFileSync(entryPath, 'utf8'))
    if (markers.length) violations.push({ file: entryPath, markers })
  }
}

inspectDirectory(distDirectory)

if (violations.length) {
  for (const violation of violations) {
    console.error(`${path.relative(projectRoot, violation.file)}: ${violation.markers.join(', ')}`)
  }
  process.exitCode = 1
}
