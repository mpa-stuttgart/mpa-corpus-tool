---
layout: home

hero:
  name: MPA-Corpus
  text: Research over test reports, with page-exact citations
  tagline: An on-premise research assistant that reads a document holdings through a pipeline of plugins and answers questions with sources you can open at the exact sentence.
  actions:
    - theme: brand
      text: User guide
      link: /guide/
    - theme: alt
      text: Core platform
      link: /develop/
    - theme: alt
      text: Write a plugin
      link: /plugins/

features:
  - title: Answers with evidence
    details: Every statement carries a citation. A number in the answer opens the cited page and highlights the sentence it rests on; a second model checks each cited sentence against the page.
  - title: A pipeline, not a script
    details: Documents are divided, read, described and embedded by a versioned pipeline of nodes. A run is a version; open work is tracked per file, and changing one step recomputes only what depends on it.
  - title: File support from plugins
    details: PDF, images and office documents are handled by plugins that run as separate services. The core never opens a file format; a third party can add one through a small, declared contract.
  - title: Nothing leaves the house
    details: All models run on local inference services. External model endpoints are refused, and the deployment isolates every component behind a deny-all network policy.
---
