import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import os from 'node:os';
import { fileURLToPath } from 'node:url';

// Unbounded jsdom workers exhaust memory on many-core hosts, so budget ~4 GiB
// each (a 4-vCPU/16 GB CI runner still gets 4). Containers may allow less than
// the host reports.
const memoryGiB = Math.min(os.totalmem(), process.constrainedMemory() || Infinity) / 2 ** 30;
const maxWorkers = Math.max(1, Math.min(os.availableParallelism(), Math.round(memoryGiB / 4), 8));

export default defineConfig({
  plugins: [react()],
  test: {
    globals: true,
    silent: 'passed-only',
    environment: 'jsdom',
    environmentOptions: {
      jsdom: {
        url: 'http://localhost:3000',
      },
    },
    setupFiles: ['./src/__tests__/setup.ts'],
    // Node 26 enables its own experimental Web Storage implementation in
    // workers. Tests use jsdom's browser storage instead, so disable Node's
    // copy to avoid one warning per worker and two competing storage owners.
    execArgv: ['--no-experimental-webstorage'],
    maxWorkers,
    testTimeout: 10000,
    include: ['src/**/*.{test,spec}.{js,mjs,cjs,ts,mts,cts,jsx,tsx}'],
    exclude: ['node_modules', 'dist'],
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json', 'html'],
      include: ['src/**/*.{ts,tsx}'],
      exclude: [
        'src/**/*.test.{ts,tsx}',
        'src/**/*.spec.{ts,tsx}',
        'src/__tests__/**',
        'src/main.tsx',
        'src/vite-env.d.ts',
      ],
      thresholds: {
        statements: 46,
        branches: 41,
        functions: 37,
        lines: 46,
      },
    },
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
});
