# SSYtDl PHP Integration Layer

These files are standalone server-to-server proxy endpoints designed for `https://sunilweb.store/youtube/`.

## Important Notice
Because the existing private PHP source code for SSYtDl has **not** been uploaded or inspected yet, these files do **not** assume or modify any existing filenames, functions, database tables, or frontend element IDs.

Before wiring them into your live frontend:
1. Upload a ZIP of your existing `youtube/` PHP files (excluding any real secrets/credentials).
2. Confirm how your current JS calls the backend (fetch/XHR URLs and expected JSON keys).
3. We can then produce a minimal, exact patch that keeps your HTML/CSS/UI intact.

## Setup
1. Set environment variables on your PHP host (`SSYTDL_API_BASE_URL` and `SSYTDL_PRIVATE_API_KEY`), OR place a `ssytdl_secrets.php` file **outside** `public_html` returning:
   ```php
   <?php
   return [
       'api_base_url' => 'https://your-heroku-app.herokuapp.com',
       'api_key' => 'YOUR_PRIVATE_API_KEY',
   ];
   ```
2. Keep `.htaccess` in this folder so `api-config.php` and `api-client.php` cannot be accessed directly from a browser.
3. Never place `SSYTDL_PRIVATE_API_KEY` inside JavaScript, HTML, or Git.
