import { defineConfig } from 'vitepress';

export default defineConfig({
  title: 'nixos-config',
  description: 'User guides for adopting and running this Nix and Local LLM setup.',
  base: process.env.DOCS_BASE ?? '/',
  themeConfig: {
    nav: [
      { text: 'Home', link: '/' },
      { text: 'Getting started', link: '/getting-started' },
      { text: 'Local LLM', link: '/local-llm' },
    ],
    search: { provider: 'local' },
    outline: [2, 3],
    sidebar: [
      {
        text: 'User Guides',
        items: [
          { text: 'Overview', link: '/' },
          { text: 'Getting started with Nix', link: '/getting-started' },
          { text: 'Using the Local LLM setup', link: '/local-llm' },
        ],
      },
    ],
    footer: {
      message:
        '<a href="https://github.com/dragoscirjan/nixos-config">Source</a> · <a href="https://github.com/dragoscirjan/nixos-config/tree/main/arch">Architecture source</a>',
    },
  },
});
