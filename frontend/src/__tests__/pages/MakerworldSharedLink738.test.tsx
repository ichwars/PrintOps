/**
 * Tests for the two MakerWorld link entry points added in #738: the
 * ``/makerworld?url=…`` deep link and the PWA share target at
 * ``/makerworld/share`` (manifest ``share_target``).
 *
 * The contract under test: a valid MakerWorld model link is handed to the
 * same resolve flow as a pasted link; a foreign or malformed link is never
 * sent to the backend and is reported to the user; the share-target route
 * forwards through the deep link instead of opening the shared URL directly.
 */

import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { Route, Routes, useSearchParams } from 'react-router';

import { render } from '../utils';
import { server } from '../mocks/server';
import { MakerworldPage } from '../../pages/MakerworldPage';
import { MakerworldShareTargetPage } from '../../pages/MakerworldShareTargetPage';
import {
  MAKERWORLD_LINK_PARAM,
  makerworldDeepLink,
  makerworldDeepLinkFromShareParams,
  normalizeMakerworldLink,
  sharedMakerworldLinkCandidate,
} from '../../utils/sharedLink';

const LINK = 'https://makerworld.com/en/models/1400373-slug#profileId-1452154';
const LINK_WITHOUT_SCHEME = 'makerworld.com/en/models/1400373';

const statusWithToken = { has_cloud_token: true, can_download: true };

function resolveResponse() {
  return {
    model_id: 1400373,
    profile_id: 1452154,
    design: {
      id: 1400373,
      title: 'Seed Starter',
      designCreator: { name: 'Meyui', avatar: '' },
      coverUrl: 'https://makerworld.bblmw.com/img/cover.png',
      license: 'Standard',
      downloadCount: 1234,
      summary: '<p>A seed starter</p>',
    },
    instances: [
      {
        id: 1452154,
        profileId: 298919107,
        title: '9 cells',
        cover: '',
        materialCnt: 1,
        needAms: false,
        downloadCount: 500,
      },
    ],
    already_imported_library_ids: [],
  };
}

function useAuthedHandlers(onResolve: (url: string) => void) {
  server.use(
    http.get('*/makerworld/status', () => HttpResponse.json(statusWithToken)),
    http.get('*/makerworld/recent-imports', () => HttpResponse.json([])),
    http.get('*/library/folders', () => HttpResponse.json([])),
    http.get('*/settings/ui-flags', () =>
      HttpResponse.json({ auto_archive: true, save_thumbnails: true, preferred_slicer: 'bambu_studio' }),
    ),
    http.post('*/makerworld/resolve', async ({ request }) => {
      const body = (await request.json()) as { url: string };
      onResolve(body.url);
      return HttpResponse.json(resolveResponse());
    }),
  );
}

function openAt(url: string) {
  window.history.replaceState({}, '', url);
}

beforeEach(() => openAt('/makerworld'));

afterEach(() => {
  server.resetHandlers();
  openAt('/makerworld');
});

describe('normalizeMakerworldLink', () => {
  it.each([
    'https://makerworld.com/en/models/1400373',
    'https://www.makerworld.com/models/1400373#profileId-1452154',
    'makerworld.com/en/models/1400373-slug-with-dashes',
    '  http://makerworld.com/models/1400373?ref=share  ',
  ])('accepts MakerWorld model link %s', (raw) => {
    const normalized = normalizeMakerworldLink(raw);
    expect(normalized).not.toBeNull();
    const parsed = new URL(normalized!);
    expect(parsed.hostname === 'makerworld.com' || parsed.hostname.endsWith('.makerworld.com')).toBe(true);
    expect(parsed.pathname).toMatch(/\/models\/\d+/);
  });

  it('adds the scheme a bare share link may miss', () => {
    expect(normalizeMakerworldLink(LINK_WITHOUT_SCHEME)).toBe(
      'https://makerworld.com/en/models/1400373',
    );
  });

  it.each([
    ['', 'empty'],
    ['   ', 'blank'],
    ['https://www.printables.com/model/123', 'foreign host'],
    ['https://makerworld.com.evil.example/en/models/1400373', 'suffix-lookalike host'],
    ['https://evilmakerworld.com/models/1400373', 'lookalike host'],
    ['https://notmakerworld.com/models/1400373', 'lookalike host'],
    ['javascript:alert(1)', 'javascript scheme'],
    ['file:///etc/passwd', 'file scheme'],
    ['https://makerworld.com/en/collections/123', 'no /models/<id> segment'],
    ['https://makerworld.com/en/models/not-a-number', 'non-numeric model id'],
  ])('rejects %s (%s)', (raw) => {
    expect(normalizeMakerworldLink(raw)).toBeNull();
  });
});

describe('share-target parameter handling', () => {
  it('prefers the url parameter', () => {
    const params = new URLSearchParams({ url: LINK, text: 'some text' });
    expect(sharedMakerworldLinkCandidate(params)).toBe(LINK);
  });

  it('finds the link inside shared text when the browser sends no url parameter', () => {
    const params = new URLSearchParams({ text: `Schau dir das an: ${LINK_WITHOUT_SCHEME}` });
    expect(sharedMakerworldLinkCandidate(params)).toBe(LINK_WITHOUT_SCHEME);
  });

  it('keeps a foreign url parameter so the page can report it as invalid', () => {
    const params = new URLSearchParams({ url: 'https://www.printables.com/model/123' });
    expect(sharedMakerworldLinkCandidate(params)).toBe('https://www.printables.com/model/123');
  });

  it('returns null when the share carries no link', () => {
    expect(sharedMakerworldLinkCandidate(new URLSearchParams({ text: 'just a note' }))).toBeNull();
  });

  it('builds an encoded deep link', () => {
    expect(makerworldDeepLink(LINK)).toBe(
      `/makerworld?url=${encodeURIComponent(LINK)}`,
    );
    expect(makerworldDeepLinkFromShareParams(new URLSearchParams({ text: `see ${LINK}` }))).toBe(
      `/makerworld?url=${encodeURIComponent(LINK)}`,
    );
  });
});

describe('MakerworldPage deep link', () => {
  it('resolves a valid shared link exactly like a pasted one', async () => {
    const resolvedUrls: string[] = [];
    useAuthedHandlers((url) => resolvedUrls.push(url));
    openAt(`/makerworld?${MAKERWORLD_LINK_PARAM}=${encodeURIComponent(LINK)}`);

    render(<MakerworldPage />);

    expect(await screen.findByText('Seed Starter')).toBeInTheDocument();
    expect(resolvedUrls).toEqual([LINK]);
    expect(screen.getByPlaceholderText(/https:\/\/makerworld\.com/i)).toHaveValue(LINK);

    // The parameter is stripped so a reload does not resolve again.
    await waitFor(() => expect(window.location.search).toBe(''));
  });

  it('does not resolve or open a foreign link from the deep link', async () => {
    const onResolve = vi.fn();
    useAuthedHandlers(onResolve);
    const foreign = 'https://www.printables.com/model/123';
    openAt(`/makerworld?${MAKERWORLD_LINK_PARAM}=${encodeURIComponent(foreign)}`);

    render(<MakerworldPage />);

    expect(await screen.findByText(/not a MakerWorld model link/i)).toBeInTheDocument();
    await waitFor(() => expect(window.location.search).toBe(''));
    expect(onResolve).not.toHaveBeenCalled();
    // Nothing was prefilled and nothing was navigated to.
    expect(screen.getByPlaceholderText(/https:\/\/makerworld\.com/i)).toHaveValue('');
    expect(window.location.pathname).toBe('/makerworld');
  });

  it('reports a shared text without any link instead of resolving', async () => {
    const onResolve = vi.fn();
    useAuthedHandlers(onResolve);
    openAt(`/makerworld?${MAKERWORLD_LINK_PARAM}=`);

    render(<MakerworldPage />);

    expect(await screen.findByText(/not a MakerWorld model link/i)).toBeInTheDocument();
    expect(onResolve).not.toHaveBeenCalled();
  });
});

describe('share-target route', () => {
  it('forwards a shared link to the deep link of the MakerWorld page', async () => {
    openAt(`/makerworld/share?${new URLSearchParams({ url: LINK }).toString()}`);

    render(<MakerworldShareTargetPage />);

    await waitFor(() =>
      expect(window.location.pathname).toBe('/makerworld'),
    );
    expect(new URLSearchParams(window.location.search).get(MAKERWORLD_LINK_PARAM)).toBe(LINK);
  });

  it('carries a link shared as text into the same validated flow', async () => {
    function Probe() {
      const [params] = useSearchParams();
      return <div>deep link {params.get(MAKERWORLD_LINK_PARAM)}</div>;
    }

    const sharedText = `Schau dir das an: ${LINK}`;
    openAt(`/makerworld/share?${new URLSearchParams({ text: sharedText }).toString()}`);
    render(
      <Routes>
        <Route path="/makerworld/share" element={<MakerworldShareTargetPage />} />
        <Route path="/makerworld" element={<Probe />} />
      </Routes>,
    );

    expect(await screen.findByText(`deep link ${LINK}`)).toBeInTheDocument();
  });

  it('forwards an invalid share to the page, which rejects it without resolving', async () => {
    const onResolve = vi.fn();
    useAuthedHandlers(onResolve);
    const foreign = 'https://www.printables.com/model/123';

    openAt(`/makerworld/share?${new URLSearchParams({ url: foreign }).toString()}`);
    render(
      <Routes>
        <Route path="/makerworld/share" element={<MakerworldShareTargetPage />} />
        <Route path="/makerworld" element={<MakerworldPage />} />
      </Routes>,
    );

    expect(await screen.findByText(/not a MakerWorld model link/i)).toBeInTheDocument();
    expect(onResolve).not.toHaveBeenCalled();
  });
});

describe('manifest share_target', () => {
  const publicManifestPath = path.resolve(process.cwd(), 'public/manifest.json');
  const staticManifestPath = path.resolve(process.cwd(), '../static/manifest.json');

  it('declares the MakerWorld share target', () => {
    const manifest = JSON.parse(fs.readFileSync(publicManifestPath, 'utf8'));
    expect(manifest.share_target).toEqual({
      action: '/makerworld/share',
      method: 'GET',
      params: { title: 'title', text: 'text', url: 'url' },
    });
  });

  it('ships the same manifest in the deployed static bundle', () => {
    const publicManifest = JSON.parse(fs.readFileSync(publicManifestPath, 'utf8'));
    const staticManifest = JSON.parse(fs.readFileSync(staticManifestPath, 'utf8'));
    expect(staticManifest.share_target).toEqual(publicManifest.share_target);
    expect(staticManifest.share_target.action).toBe('/makerworld/share');
  });
});
