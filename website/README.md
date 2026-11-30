# Tautullby docs

The Tautullby documentation site, built with Docusaurus 3. It needs Node 20+ and Python 3.11+.

## Run it locally

```
cd website
npm ci
npm start
```

The site opens at http://localhost:3000. Search works only in a production build.

## Build and publish

Run `npm run build`, then `npm run serve` to preview it. `build/` holds the static site. `DOCS_URL` and `DOCS_BASE_URL` set the site URL and base path. Give `serve` the same values as `build`.

The **Build Docs** workflow validates changes on `nightly` and pull requests. When documentation changes land on `main`, a successful build publishes to GitHub Pages at `https://flawkee.github.io/Tautullby/`. The workflow reads the production URL and base path from Pages settings. Choose **GitHub Actions** as the source under **Settings → Pages**.

For Cloudflare Pages deployments, set `DOCS_URL` and `NIGHTLY_DOCS_URL` to the deployed sites. Preview branches use noindex. The existing redirects keep older documentation paths available.

## Generated pages

`generate-docs.py` writes two pages before every start and build. Git ignores both.

- `docs/api-reference.md` comes from the docstrings in `tautullby/api2.py` and `tautullby/webserve.py`.
- `docs/exporter-guide.md` is `docs/_exporter-guide.md` with the field tables from `build_export_docs()` in `tautullby/exporter.py`. Edit the prose in `docs/_exporter-guide.md`.
