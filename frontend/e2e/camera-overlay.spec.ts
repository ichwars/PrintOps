import { expect, test, type Locator } from '@playwright/test';

const cameraFrame = `<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="900">
  <rect width="1600" height="900" fill="#98aab8"/>
</svg>`;

async function expectTemperatureAboveImage(temperature: Locator) {
  await expect.poll(() => temperature.evaluate(text => {
    const image = document.querySelector<HTMLImageElement>('img[alt="Camera stream"]');
    if (!image?.naturalWidth) return 'waiting for camera image';

    const labelBounds = text.getBoundingClientRect();
    const imageBounds = image.getBoundingClientRect();
    const left = Math.max(labelBounds.left, imageBounds.left);
    const right = Math.min(labelBounds.right, imageBounds.right);
    const top = Math.max(labelBounds.top, imageBounds.top);
    const bottom = Math.min(labelBounds.bottom, imageBounds.bottom);
    if (left >= right || top >= bottom) return 'image and temperature do not overlap';

    const x = (left + right) / 2;
    const y = (top + bottom) / 2;
    if (document.elementFromPoint(x, y) !== image) return 'camera image cannot receive pointer input';

    // Include the click-through temperature text in hit testing to check paint order.
    text.style.pointerEvents = 'auto';
    try {
      return document.elementFromPoint(x, y) === text ? 'temperature above image' : 'temperature covered';
    } finally {
      text.style.removeProperty('pointer-events');
    }
  })).toBe('temperature above image');
}

test.use({ viewport: { width: 646, height: 333 } });

test('popup camera keeps temperatures above the live image and snapshot', async ({ page }) => {
  await page.addInitScript(() => {
    window.name = 'camera-1';
    localStorage.setItem('bambutrack_language', 'en');
    localStorage.setItem('cameraWindowState', JSON.stringify({ width: 646, height: 333, left: 0, top: 0 }));
  });
  await page.route('**/sw-register.js', route => route.fulfill({ contentType: 'application/javascript', body: '' }));
  await page.route('**/api/v1/**', route => {
    switch (new URL(route.request().url()).pathname) {
      case '/api/v1/auth/status':
        return route.fulfill({ json: { auth_enabled: false, requires_setup: false } });
      case '/api/v1/inventory/colors/map':
        return route.fulfill({ json: { colors: {}, by_material: {}, bambu: [], preset_materials: {} } });
      case '/api/v1/printers/1':
        return route.fulfill({ json: { id: 1, name: 'Test printer', serial_number: 'test-camera', external_camera_enabled: true } });
      case '/api/v1/printers/1/status':
        return route.fulfill({ json: { connected: true, temperatures: { nozzle: 217, nozzle_2: 220, bed: 65, chamber: 34 } } });
      case '/api/v1/printers/1/camera/snapshot':
      case '/api/v1/printers/1/camera/stream':
        return route.fulfill({ contentType: 'image/svg+xml', body: cameraFrame });
      default:
        return route.fulfill({ json: {} });
    }
  });

  await page.goto('/camera/1');
  const temperature = page.getByText('217°C / 220°C');
  const image = page.getByRole('img', { name: 'Camera stream' });
  await expect(image).toHaveAttribute('src', /\/camera\/stream\?/);
  await expect(temperature).toBeVisible();
  await expectTemperatureAboveImage(temperature);

  await page.getByTitle('Zoom in', { exact: true }).click();
  await expect(page.getByTitle('Reset zoom')).toHaveText('150%');
  await expectTemperatureAboveImage(temperature);

  await page.getByRole('button', { name: 'Snapshot', exact: true }).click();
  await expect(image).toHaveAttribute('src', /\/camera\/snapshot\?/);
  await expectTemperatureAboveImage(temperature);

  await page.getByTitle('Toggle temperature overlay').click();
  await expect(temperature).toBeHidden();
});
