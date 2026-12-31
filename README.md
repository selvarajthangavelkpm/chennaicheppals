# Chennai Cheppals

Double-click **start-site.bat** in this folder. On first launch, it finds or installs Python 3.12, sets up the project virtual environment, installs the pinned packages, creates the SQLite database, and prompts for a CMS username and password. Internet access is needed if packages or Python must be downloaded. Use the same launcher for later starts.

- Site http://127.0.0.1:8001/
- Admin http://127.0.0.1:8001/admin/login/
- Alternate port `start-site.bat 8127`
- Stop the local server with Ctrl+C.

The launcher only listens on loopback. Its SQLite database, private uploads, and generated local secret live in `.runtime` unless `SITE_DATA_DIR` is set. Restarting the site preserves pages, images, settings, and accounts. Google Fonts, Font Awesome, and the original placeholder images still use external URLs.

## Managing products

Sign in and choose **Products → Add a product**. Enter the name, add an optional description, and upload a photo or choose one from Media. Save a draft or publish it to show it at http://127.0.0.1:8001/products/. Use **Hide product** to remove it from public view. Published changes appear as soon as you save. Tamil text is optional and falls back to English.

The product editor accepts a cover photo and up to seven extra photos. Enter MRP and shop price in rupees, optionally set the stock status, and list sizes separated by commas. List only sold-out sizes under **Unavailable sizes**. The public product page shows the overall stock status and per-size availability.

Set **Brand**, **Colour**, and **Audience** when relevant. To show alternate colours or audiences on the same product page, create one product per version and give them the same **Variant group** code. Publish each version you want customers to browse. Each version can have its own photos, prices, and available sizes. Enter measurements or fit notes in **Size guide and fit notes**.

## Editing the site

Save content as a draft, preview either language, and select the revision to publish. Publishing an earlier revision restores that version. For a new calendar year, enter the year and save the draft. Its image selector appears after the draft reloads. Upload images under **Media** and add English and Tamil alt text before attaching them to a page. The old photo manager kept images in the owner's browser profile. Upload those photos from the original files or recover them from that profile if needed.

Use **Shop photos** on the dashboard to upload a storefront or interior image directly. Select **Save draft**, then **Publish revision** to show the images on the homepage.

Use **Homepage slideshow** on the dashboard to upload up to four photos. Each slide accepts up to 32 MiB and is resized and saved as WebP. Other image uploads retain their 8 MiB limit. If you deploy behind a proxy, allow enough request-body space for the combined size of the images you upload together.

The original HTML is a private migration source. The Django app provides a redirect at its old URL. Use the new site as the public document root through the WSGI application.

## Local operator commands

After the first launch, run these in PowerShell from the project folder.

```powershell
$env:CHEPPALS_LOCAL = '1'
$env:DJANGO_SECRET_KEY = (Get-Content -LiteralPath '.runtime/local-secret' -Raw).Trim()
.\.venv\Scripts\python.exe manage.py manage_admin
.\.venv\Scripts\python.exe manage.py manage_admin --username YOUR_USERNAME --reset
.\.venv\Scripts\python.exe manage.py manage_admin --username YOUR_USERNAME --disable
.\.venv\Scripts\python.exe manage.py test
```

Stop the app before running `manage.py backup_site` with the same environment. It creates a timestamped snapshot in `.runtime/backups` containing SQLite and the uploads. To restore, stop the server, back up the current data, and restore both the database and upload directory from the same snapshot. Keep the current local secret to preserve session signing, or rotate it if you want all users to log in again. Restart and check the localized home page and uploaded images.

For a static rollback copy, pause admin writes and run `manage.py export_fallback`. It exports published pages, current images, and styles under `.runtime/fallbacks`. Serve that folder as a static site at the domain root during rollback.

## Production

Use one host with persistent private local disk for SQLite and uploads. Set the variables in `.env.example` through the hosting environment. The example file is a reference. Use a dedicated runtime account with write access to the data directory. Apply `manage.py migrate`, `manage.py seed_site`, `manage.py collectstatic --noinput`, and run `manage.py check --deploy`. Run `waitress-serve --listen=127.0.0.1:8001 config.wsgi:application` behind your HTTPS proxy. The proxy serves the collected static assets under `/static/`, strips incoming forwarded headers, and sends its own HTTPS indicator. Set `CHEPPALS_TRUST_HTTPS_PROXY=1` only when that trusted proxy is in place. Set the proxy upload limit to accommodate an 8 MiB image plus the form body. Run `manage.py clearsessions` on a schedule to remove expired Django session rows.

The public styles are checked in. To rebuild after editing utility classes, use the Tailwind CSS 3.4 CLI with `-c tailwind.config.js -i scripts/tailwind-input.css -o cms/static/cms/tailwind.css --minify`.

