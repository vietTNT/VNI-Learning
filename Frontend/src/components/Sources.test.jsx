import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, test, vi } from 'vitest'
import Sources from './Sources'
import api from '../lib/api'

vi.mock('../lib/api', () => ({ default: { get: vi.fn() } }))

beforeEach(() => {
  api.get.mockResolvedValue({
    data: {
      dictionaries: [{
        name: 'JMdict',
        publisher: 'Electronic Dictionary Research and Development Group (EDRDG)',
        source_version: 'JMdict-2026-07-29',
        generated_on: '2026-07-29',
        checksum_sha256: 'd99a7328',
        license_name: 'Creative Commons Attribution-ShareAlike 4.0',
        license_url: 'https://www.edrdg.org/edrdg/licence.html',
        project_url: 'https://www.edrdg.org/wiki/index.php/JMdict-EDICT_Dictionary_Project',
      }],
    },
  })
})

test('shows JMdict attribution, version, checksum and licence links', async () => {
  render(<MemoryRouter><Sources /></MemoryRouter>)

  expect(await screen.findByText('JMdict-2026-07-29')).toBeInTheDocument()
  expect(screen.getByText('d99a7328')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: /Creative Commons/i })).toHaveAttribute(
    'href',
    'https://www.edrdg.org/edrdg/licence.html',
  )
  expect(api.get).toHaveBeenCalledWith('sources/')
})
