# Django GlobalConfig documentation

Use Node.js 24 LTS and the npm version in `package.json`. From `docs/`, run
`npm ci` to install dependencies and `npm run docs:dev` for local preview.

## Publish documentation for a new version

Keep the English articles in `versioned_docs/version-VERSION/` and their
Russian counterparts in
`i18n/ru/docusaurus-plugin-content-docs/version-VERSION/`.
Save that version's navigation as
`versioned_sidebars/version-VERSION-sidebars.json` and its Russian sidebar
labels as `i18n/ru/docusaurus-plugin-content-docs/version-VERSION.json`.

Put the desired default version first in `versions.json`. The site and local
preview serve it at `/docs/` and `/ru/docs/`. Other versions keep their own URLs.
For each release, add its new files and leave earlier version directories intact.

Run `npm run docs:typecheck` and `npm run docs:build` before publishing.
The release workflow checks that the package version, release tag and default
documentation version match, and that the English and Russian articles are paired.

See the [deployment guide](../.github/docs/README.md) for server and CI setup.
