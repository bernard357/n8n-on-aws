import { defineConfig } from 'vitepress'
import { withMermaid } from 'vitepress-plugin-mermaid'

// https://vitepress.dev/reference/site-config
export default withMermaid(
  defineConfig({
    title: 'n8n-on-aws',
    description:
      'One YAML file, every shade of n8n on AWS. A configuration-driven CLI that generates AWS CDK stacks.',
    // Served from the project Pages URL bernard357.github.io/n8n-on-aws/.
    base: '/n8n-on-aws/',
    lang: 'en-US',
    cleanUrls: true,
    lastUpdated: true,
    // Pre-bundle Mermaid's CommonJS dependencies for the dev server.
    vite: {
      optimizeDeps: {
        include: ['mermaid', 'dayjs', 'fastdom', 'cytoscape'],
      },
    },
    themeConfig: {
      nav: [
        { text: 'Getting started', link: '/getting-started' },
        { text: 'Shapes', link: '/shapes' },
        { text: 'PyPI', link: 'https://pypi.org/project/n8n-on-aws/' },
        { text: 'GitHub', link: 'https://github.com/bernard357/n8n-on-aws' },
      ],
      editLink: {
        pattern:
          'https://github.com/bernard357/n8n-on-aws/edit/main/documentation/:path',
        text: 'Edit this page on GitHub',
      },
      sidebar: [
        {
          text: 'Use',
          items: [
            { text: 'Getting started', link: '/getting-started' },
            { text: 'Shapes', link: '/shapes' },
            { text: 'Architecture', link: '/architecture' },
            { text: 'Operating', link: '/operating' },
            { text: 'CLI reference', link: '/cli-reference' },
          ],
        },
        {
          text: 'Design',
          items: [
            { text: 'Deployment options', link: '/deployment-options-workbook' },
            { text: 'Configuration reference', link: '/configuration-reference' },
            { text: 'CLI and assistant', link: '/cli-design-workbook' },
            { text: 'Licensing', link: '/licensing-workbook' },
            { text: 'FinOps', link: '/finops-workbook' },
            { text: 'Application Signals', link: '/application-signals-workbook' },
          ],
        },
      ],
      outline: { level: [2, 3], label: 'On this page' },
      search: { provider: 'local' },
      socialLinks: [
        { icon: 'github', link: 'https://github.com/bernard357/n8n-on-aws' },
      ],
    },
  }),
)
