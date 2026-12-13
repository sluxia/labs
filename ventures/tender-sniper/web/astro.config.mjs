import { defineConfig } from 'astro/config';

export default defineConfig({
  output: 'static',
  site: 'https://sluxia.github.io',
  base: process.env.ASTRO_BASE || '/',
  build: {
    format: 'directory',
  },
});
