import { defineConfig } from 'vitepress';

export default defineConfig({
  title: 'nixos-config architecture',
  description: 'How the Nix flake, configured hosts, and Local LLM stack function.',
  base: process.env.ENGINEERING_BASE ?? '/',
  vite: { server: { port: 5174 } },
  themeConfig: {
    nav: [
      { text: 'Overview', link: '/' },
      { text: 'Hosts', link: '/hosts' },
      { text: 'Local LLM', link: '/local-llm' },
    ],
    search: { provider: 'local' },
    outline: [2, 3],
    sidebar: [
      {
        text: 'Architecture',
        items: [
          { text: 'System overview', link: '/' },
          { text: 'Configured hosts', link: '/hosts' },
          { text: 'Local LLM architecture', link: '/local-llm' },
        ],
      },
    ],
    footer: {
      message:
        '<a href="https://github.com/dragoscirjan/nixos-config/tree/main/docs">User documentation source</a> · <a href="https://github.com/dragoscirjan/nixos-config">Repository</a>',
    },
  },
});
