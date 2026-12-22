import { bootstrapApplication } from '@angular/platform-browser';
import { appConfig } from './app/app.config';
import { App } from './app/app';

bootstrapApplication(App, appConfig).catch((err) => console.error(err));

// The POS keeps a copy of the app on the device so it opens without internet (offline cash mode).
if ('serviceWorker' in navigator && location.pathname.startsWith('/pos')) {
  navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(() => undefined);
}
