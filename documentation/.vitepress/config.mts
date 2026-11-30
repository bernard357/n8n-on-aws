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
        { text: 'Concepts', link: '/concepts' },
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
          text: 'Start here',
          items: [
            { text: 'Why', link: '/why' },
            { text: 'n8n', link: '/n8n-workbook' },
            { text: 'Concepts', link: '/concepts' },
            { text: 'Getting started', link: '/getting-started' },
          ],
        },
        {
          text: 'Guides',
          items: [
            { text: 'Use your own domain', link: '/guides/custom-domain' },
            { text: 'Choose a login wall', link: '/guides/login-wall' },
            { text: 'Scale to workers', link: '/guides/scale-workers' },
            { text: 'Reuse what you have', link: '/guides/existing-resources' },
            { text: 'Reach AWS services', link: '/guides/aws-services-from-workflows' },
            { text: 'Run n8n on EKS', link: '/guides/eks' },
            { text: 'Back up and restore', link: '/guides/backup-and-restore' },
            { text: 'Upgrade n8n', link: '/guides/upgrade-n8n' },
            { text: 'Operating', link: '/operating' },
            { text: 'Troubleshooting', link: '/troubleshooting' },
          ],
        },
        {
          text: 'Reference',
          items: [
            { text: 'Configuration', link: '/configuration-reference' },
            { text: 'CLI', link: '/cli-reference' },
            { text: 'Finding codes', link: '/finding-codes' },
            { text: 'Shapes', link: '/shapes' },
            { text: 'Architecture', link: '/architecture' },
          ],
        },
        {
          text: 'Design notes',
          items: [
            { text: 'Deployment options', link: '/deployment-options-workbook' },
            { text: 'Configuration design', link: '/configuration-design-workbook' },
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
