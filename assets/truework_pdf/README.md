# TRUEWORK PDF assets

`download.js` builds an AcroForm in the browser using the current inputs on the TRUEWORK sheet. The printable artwork is reused as the page background.

`vendor.js.gz` bundles pdf-lib 1.17.1 and @pdf-lib/fontkit 1.1.1. It is embedded in the TRUEWORK editor so the export can work without a CDN. To rebuild with esbuild 0.27.0, use an entry file beside the installed packages containing:

```js
export {PDFDocument, PDFName} from "pdf-lib";
export {default as fontkit} from "@pdf-lib/fontkit";
```

```sh
npx esbuild exports.js --bundle --platform=browser --minify --format=iife \
  --global-name=TrueworkPdf --legal-comments=inline --outfile=vendor.js
gzip -n -9 -c vendor.js > vendor.js.gz
```

`NotoSans.ttf` is a subset of Noto Sans Regular covering Latin, Greek, Cyrillic and common punctuation. The complete bundled subset is embedded in each PDF so its glyphs are available for later edits.

```sh
pyftsubset NotoSans-Regular.ttf \
  --unicodes='U+0000-052F,U+1E00-1FFF,U+2000-206F,U+20AC,U+2116,U+2212' \
  --name-IDs='*' --output-file=NotoSans.ttf
```

License notices are in [LICENSES.txt](LICENSES.txt).
