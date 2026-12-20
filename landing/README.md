# Tablyx landing page

A static marketing site for Tablyx: plain HTML, CSS and JavaScript, with no build step, no server code, no cookies and no tracking. It runs on any ordinary web host, including GoDaddy shared hosting (cPanel).

This folder is separate from the app. The app (`frontend/` and `backend/`) is hosted somewhere else; this page only links to it.

## What's in the folder

| File | What it is |
| --- | --- |
| `index.html` | The page |
| `404.html` | The "page not found" page |
| `css/styles.css` | All the styling |
| `js/config.js` | **The two values you set before uploading** |
| `js/main.js` | Fills in links from `config.js`, the phone menu, and the footer year |
| `assets/` | Logo and product screenshots |
| `favicon.ico`, `robots.txt` | Browser tab icon, search engine rules |
| `.htaccess` | Apache settings: HTTPS redirect, compression, caching, security headers, 404 page |

## 1. Set your two values

Open `js/config.js` and change:

```js
window.TABLYX = {
  APP_URL: 'https://app.example.com',     // where the Tablyx app is hosted; "Sign in" links go to APP_URL + /admin/login
  CONTACT_EMAIL: 'hello@example.com',     // where "Request beta access" emails go
};
```

The beta buttons open the visitor's email app with a message addressed to `CONTACT_EMAIL`. GoDaddy static hosting can't run a form handler, so email is the simplest way to take requests without one.

## 2. Upload to GoDaddy

**Using cPanel File Manager:**

1. Sign in to GoDaddy, open **My Products**, and choose **Manage** next to your Web Hosting (cPanel) plan, then **cPanel Admin**.
2. Open **File Manager** and go to `public_html` (or your domain's folder if it's an add-on domain).
3. In **Settings** (top right), tick **Show Hidden Files (dotfiles)** so you can see `.htaccess`.
4. Upload everything **inside** this `landing` folder, not the folder itself. The easy way is to zip the contents, upload the zip, then right-click it and choose **Extract**. Delete the zip afterwards.
5. `index.html` should sit directly in `public_html`, next to `css/`, `js/` and `assets/`.

**Using FTP (FileZilla or similar):** create an FTP account in cPanel under **FTP Accounts**, connect, and copy the contents of this folder into `public_html`. Make sure hidden files are shown so `.htaccess` is uploaded too.

If `public_html` already has an `index.html` or `.htaccess` from GoDaddy's starter page, replace them.

## 3. Turn on HTTPS

`.htaccess` sends every visitor to `https://`. So turn on SSL first: in cPanel open **SSL/TLS Status** and run **AutoSSL** for your domain (it's free on cPanel plans), or install the certificate GoDaddy gives you. If the site won't load right after upload, SSL is usually not active yet. Wait for it, or temporarily delete the HTTPS lines in `.htaccess`.

## 4. Check it

- Open your domain on a computer and on a phone, and try the menu button on the phone.
- Click **Sign in** and make sure it reaches your app.
- Click **Request beta access** and make sure the email is addressed correctly.
- Visit `/anything-made-up` and you should see the 404 page.

## Installing in a subfolder instead

If the page lives at `yourdomain.ca/tablyx/` rather than the domain root, `index.html` works as is. Change `ErrorDocument 404 /404.html` in `.htaccess` to `/tablyx/404.html`, and in `404.html` change `/css/styles.css`, `/favicon.ico` and `href="/"` to start with `/tablyx/`.

## Changing things later

- **Text:** edit `index.html`. Every section is plain HTML.
- **Prices:** in the `#pricing` section of `index.html`. Keep them in step with the plans in the platform portal.
- **Screenshots:** replace the files in `assets/`, keeping the same names (or update the `src` in `index.html`).
- **Colours:** the variables at the top of `css/styles.css`.

After an update, browsers may hold the old CSS for up to a week. To force a refresh, change `css/styles.css` to `css/styles.css?v=2` in `index.html`.

## Fonts and privacy

The headings use Archivo and JetBrains Mono from Google Fonts, so visitors' browsers fetch them from Google. If you'd rather not, download the font files, put them in `assets/fonts/`, swap the Google Fonts `<link>` for `@font-face` rules in the CSS, and remove `fonts.googleapis.com` and `fonts.gstatic.com` from the Content-Security-Policy in `.htaccess`.

## Preview on your own computer

From this folder run `python3 -m http.server 8080` and open http://localhost:8080. (`.htaccess` is not used by that server; it only matters on Apache.)
