import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test } from 'vitest'

import {
  findForbiddenClientEnvKeys,
  findForbiddenClientSecretMarkers,
} from './envSecurity'

test('detects client secret declarations without returning their values', () => {
  const content = [
    'VITE_GOOGLE_CLIENT_ID=public-client-id',
    'VITE_GOOGLE_CLIENT_SECRET=sensitive-value',
  ].join('\n')

  expect(findForbiddenClientEnvKeys(content)).toEqual(['VITE_GOOGLE_CLIENT_SECRET'])
})

test('the local frontend environment does not declare client secrets', () => {
  const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
  const envPath = path.join(projectRoot, '.env')
  const content = fs.existsSync(envPath) ? fs.readFileSync(envPath, 'utf8') : ''

  expect(findForbiddenClientEnvKeys(content)).toEqual([])
})

test('detects forbidden secret markers in generated bundle content', () => {
  const bundle = 'const forbidden="VITE_GOOGLE_CLIENT_SECRET";'

  expect(findForbiddenClientSecretMarkers(bundle)).toEqual([
    'VITE_GOOGLE_CLIENT_SECRET',
  ])
})

test('frontend source never calls the local Ollama port directly', () => {
  const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
  const sourceRoot = path.join(projectRoot, 'src')
  const source = []

  function collect(directory) {
    for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
      const entryPath = path.join(directory, entry.name)
      if (entry.isDirectory()) collect(entryPath)
      else if (!entry.name.endsWith('.test.js')) source.push(fs.readFileSync(entryPath, 'utf8'))
    }
  }

  collect(sourceRoot)
  expect(source.join('\n')).not.toContain('11434')
})
