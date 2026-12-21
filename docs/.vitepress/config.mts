import { defineConfig, type DefaultTheme } from 'vitepress'

// One page tree, two languages: English at the root, German under /de/.
// Both sidebars are built from the same list so a page cannot exist in one
// language's navigation and be missing from the other's.

type Page = { path: string; en: string; de: string }
type Section = { dir: string; en: string; de: string; pages: Page[] }

const SECTIONS: Section[] = [
  {
    dir: 'guide',
    en: 'User guide',
    de: 'Benutzerhandbuch',
    pages: [
      { path: '', en: 'Introduction', de: 'Einführung' },
      { path: 'getting-started', en: 'Getting started', de: 'Erste Schritte' },
      { path: 'search', en: 'Searching the holdings', de: 'Im Bestand suchen' },
      { path: 'research-agent', en: 'The research agent', de: 'Der Recherche-Agent' },
      { path: 'swarm-research', en: 'Research with subagents', de: 'Recherche mit Subagents' },
      { path: 'projects', en: 'Projects and groups', de: 'Projekte und Gruppen' },
      { path: 'administration', en: 'Administration', de: 'Verwaltung' },
      { path: 'usage', en: 'What a group uses', de: 'Was eine Gruppe verbraucht' },
    ],
  },
  {
    dir: 'develop',
    en: 'Core platform',
    de: 'Kernplattform',
    pages: [
      { path: '', en: 'Overview', de: 'Überblick' },
      { path: 'architecture', en: 'Architecture', de: 'Architektur' },
      { path: 'pipeline-engine', en: 'Pipeline engine', de: 'Pipeline-Engine' },
      { path: 'data-model', en: 'Data model', de: 'Datenmodell' },
      { path: 'retrieval', en: 'Search and retrieval', de: 'Suche und Retrieval' },
      { path: 'pipelines/text-rag', en: 'Pipeline: text RAG', de: 'Pipeline: Text-RAG' },
      { path: 'pipelines/deep-multimodal', en: 'Pipeline: deep multimodal RAG', de: 'Pipeline: tiefes multimodales RAG' },
      { path: 'research-agent', en: 'Research agent', de: 'Recherche-Agent' },
      { path: 'access-and-auth', en: 'Access and sign-in', de: 'Zugriff und Anmeldung' },
      { path: 'usage', en: 'Usage per group', de: 'Nutzung je Gruppe' },
      { path: 'frontend', en: 'Frontend', de: 'Frontend' },
      { path: 'query-language', en: 'Query language', de: 'Abfragesprache' },
      { path: 'guided-tours', en: 'Guided tours', de: 'Geführte Touren' },
      { path: 'comparison-lab', en: 'Comparison lab', de: 'Vergleichslabor' },
      { path: 'configuration', en: 'Configuration', de: 'Konfiguration' },
      { path: 'deployment', en: 'Deployment', de: 'Bereitstellung' },
      { path: 'dir-agent', en: 'Directory agent', de: 'Verzeichnis-Agent' },
      { path: 'testing', en: 'Testing and code quality', de: 'Tests und Codequalität' },
    ],
  },
  {
    dir: 'plugins',
    en: 'Plugin development',
    de: 'Plugin-Entwicklung',
    pages: [
      { path: '', en: 'Plugins', de: 'Plugins' },
      { path: 'quickstart', en: 'Quickstart', de: 'Schnellstart' },
      { path: 'contract', en: 'The plugin contract', de: 'Der Plugin-Contract' },
      { path: 'host-services', en: 'Core services', de: 'Kern-Dienste' },
      { path: 'helpers', en: 'Helpers', de: 'Helper' },
      { path: 'ui', en: 'Plugin UIs', de: 'Plugin-UIs' },
      { path: 'reference-plugins', en: 'Reference plugins', de: 'Referenz-Plugins' },
    ],
  },
]

function sidebar(lang: 'en' | 'de'): DefaultTheme.SidebarMulti {
  const prefix = lang === 'en' ? '/' : '/de/'
  const out: DefaultTheme.SidebarMulti = {}
  for (const section of SECTIONS) {
    out[`${prefix}${section.dir}/`] = [
      {
        text: section[lang],
        items: section.pages.map((p) => ({
          text: p[lang],
          link: `${prefix}${section.dir}/${p.path}`,
        })),
      },
    ]
  }
  return out
}

function nav(lang: 'en' | 'de'): DefaultTheme.NavItem[] {
  const prefix = lang === 'en' ? '/' : '/de/'
  return SECTIONS.map((s) => ({
    text: s[lang],
    link: `${prefix}${s.dir}/`,
    activeMatch: `^${prefix}${s.dir}/`,
  }))
}

export default defineConfig({
  title: 'MPA-Corpus',
  // Where the site is served: `/` locally, the repository's path on GitHub
  // Pages (.github/workflows/docs.yml passes it from actions/configure-pages).
  base: process.env.DOCS_BASE || '/',
  cleanUrls: true,
  lastUpdated: false,
  // Old internal notes are not part of the site.
  srcExclude: ['**/README.md'],
  themeConfig: {
    search: { provider: 'local' },
  },
  locales: {
    root: {
      label: 'English',
      lang: 'en',
      description: 'A research assistant over test reports that answers with page-exact citations.',
      themeConfig: {
        nav: nav('en'),
        sidebar: sidebar('en'),
        outline: { level: [2, 3] },
      },
    },
    de: {
      label: 'Deutsch',
      lang: 'de',
      link: '/de/',
      description: 'Ein Recherche-Assistent über Prüfberichte, der seitengenau belegt.',
      themeConfig: {
        nav: nav('de'),
        sidebar: sidebar('de'),
        outline: { level: [2, 3], label: 'Auf dieser Seite' },
        docFooter: { prev: 'Vorherige Seite', next: 'Nächste Seite' },
        darkModeSwitchLabel: 'Darstellung',
        sidebarMenuLabel: 'Menü',
        returnToTopLabel: 'Nach oben',
        langMenuLabel: 'Sprache wechseln',
      },
    },
  },
})
