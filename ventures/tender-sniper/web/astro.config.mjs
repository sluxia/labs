import { defineConfig } from 'astro/config';

export default defineConfig({
  output: 'static',
  site: process.env.ASTRO_SITE || 'https://openittenders.com',
  base: process.env.ASTRO_BASE || '/',
  build: {
    format: 'directory',
    assets: '_assets',
  },
});
