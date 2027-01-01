import { afterAll, afterEach, beforeAll, expect, it } from 'vitest';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { backupsSlicerMethods } from '../../api/client/backups-slicer';

const server = setupServer();
beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

const PREVIEW = '*/api/v1/library/files/:id/geometry-preview';

it('reads the sliced package as a blob, not as JSON (#835)', async () => {
  const bytes = new Uint8Array([0x50, 0x4b, 0x03, 0x04]);
  server.use(
    http.post(PREVIEW, () =>
      new HttpResponse(bytes, {
        headers: { 'Content-Type': 'application/vnd.ms-package.3dmanufacturing-3dmodel' },
      }),
    ),
  );

  const blob = await backupsSlicerMethods.previewLibraryFileGeometry(7, { plate: 1 });

  expect(blob.size).toBe(bytes.length);
});

it('sends the body a slice would send', async () => {
  let submitted: unknown;
  server.use(
    http.post(PREVIEW, async ({ request }) => {
      submitted = await request.json();
      return new HttpResponse(new Uint8Array([1]));
    }),
  );

  await backupsSlicerMethods.previewLibraryFileGeometry(7, { plate: 2 });

  expect(submitted).toEqual({ plate: 2 });
});

it('surfaces the refusal when the preview queue is full', async () => {
  server.use(
    http.post(PREVIEW, () =>
      HttpResponse.json(
        { detail: 'Too many previews are queued. Try again in a moment.' },
        { status: 503, headers: { 'Retry-After': '1' } },
      ),
    ),
  );

  await expect(backupsSlicerMethods.previewLibraryFileGeometry(7, { plate: 1 })).rejects.toThrow(
    'Too many previews are queued. Try again in a moment.',
  );
});

it('hangs up when the caller aborts, so the queue slot is released', async () => {
  server.use(http.post(PREVIEW, () => new HttpResponse(new Uint8Array([1]))));
  const controller = new AbortController();
  controller.abort();

  await expect(
    backupsSlicerMethods.previewLibraryFileGeometry(7, { plate: 1 }, controller.signal),
  ).rejects.toThrow();
});
