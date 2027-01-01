import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter, Route, Routes } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../lib/api', () => ({
  fetchHacklessEngines: vi.fn().mockResolvedValue([]),
  fetchHacklessAssessments: vi.fn().mockResolvedValue([]),
  fetchHacklessAssessment: vi.fn().mockResolvedValue(null),
  validateHacklessScope: vi.fn().mockResolvedValue(null),
}));

import {
  HACKLESS_SECTIONS,
  HacklessWorkspace,
  sectionForPath,
} from './HacklessWorkspace';
import { useHacklessStore } from '../../lib/hacklessStore';

function renderAt(path: string): string {
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/hackless" element={<HacklessWorkspace />}>
          <Route index element={<div>COMMAND OUTLET</div>} />
          <Route path="evidence" element={<div>EVIDENCE OUTLET</div>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  useHacklessStore.setState({ validation: null });
});

describe('HACKLESS workspace shell', () => {
  it('defines all A-H sections in order with dedicated paths', () => {
    expect(HACKLESS_SECTIONS.map((section) => section.letter)).toEqual([
      'A',
      'B',
      'C',
      'D',
      'E',
      'F',
      'G',
      'H',
    ]);
    expect(HACKLESS_SECTIONS.map((section) => section.path)).toEqual([
      '/hackless',
      '/hackless/brain',
      '/hackless/engines',
      '/hackless/operations',
      '/hackless/remediation',
      '/hackless/tools',
      '/hackless/plugins',
      '/hackless/evidence',
    ]);
    expect(sectionForPath('/hackless/tools').key).toBe('tools');
    expect(sectionForPath('/hackless/evidence/').key).toBe('evidence');
    expect(sectionForPath('/hackless/unknown').key).toBe('command');
  });

  it('renders the dedicated shell, section navigation and outlet', () => {
    const html = renderAt('/hackless/evidence');
    expect(html).toContain('HACKLESS');
    expect(html).toContain('Lab Security Workspace');
    expect(html).toContain('Command Center');
    expect(html).toContain('AI Security Brain');
    expect(html).toContain('Security Engines');
    expect(html).toContain('Security Operations');
    expect(html).toContain('Remediation Center');
    expect(html).toContain('Security Tools Center');
    expect(html).toContain('Plugin Center');
    expect(html).toContain('Evidence &amp; Reports');
    expect(html).toContain('EVIDENCE OUTLET');
    expect(html).toContain('Scope unchecked');
    expect(html).toContain('OpenJarvis');
  });

  it('renders the command center outlet at the workspace index', () => {
    const html = renderAt('/hackless');
    expect(html).toContain('COMMAND OUTLET');
  });
});
