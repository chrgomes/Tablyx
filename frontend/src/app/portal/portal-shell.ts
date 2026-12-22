import { Component, inject, signal } from '@angular/core';
import { ActivatedRoute, RouterLink, RouterOutlet } from '@angular/router';
import { toApiError } from '../core/api';
import { PortalStore } from './portal-api';

/** Restaurant-branded frame of the ordering portal: /order/:slug/... */
@Component({
  selector: 'app-portal-shell',
  imports: [RouterOutlet, RouterLink],
  template: `
    @if (error()) {
      <div class="vh-100 d-flex align-items-center justify-content-center p-3 text-center">
        <div><i class="bi bi-shop display-4 text-secondary"></i>
          <h1 class="h4 mt-2">{{ error() }}</h1>
          <p class="text-secondary">Check the link, or contact the restaurant.</p></div>
      </div>
    } @else if (!p.store()) {
      <div class="vh-100 d-flex align-items-center justify-content-center"><span class="spinner-border"></span></div>
    } @else {
      @let s = p.store()!;
      <div class="portal min-vh-100 d-flex flex-column" [style.--brand]="s.brand_color || '#0d6efd'">
        <nav class="navbar brand-bar px-3 sticky-top shadow-sm">
          <a class="navbar-brand d-flex align-items-center text-white me-auto" [routerLink]="['/order', s.slug]">
            @if (s.logo_url) { <img [src]="s.logo_url" alt="" class="logo me-2"> }
            <span class="fw-semibold">{{ s.name }}</span></a>
          <a class="btn btn-sm btn-light" [routerLink]="['/order', s.slug, 'account']" data-test="account-link">
            <i class="bi bi-person-circle me-1"></i>{{ p.customer()?.first_name || 'Sign in' }}</a>
        </nav>
        <main class="flex-grow-1"><router-outlet /></main>
        <footer class="small text-secondary text-center py-3 border-top">
          {{ s.restaurant_name }}@if (!s.stops_mode) { · {{ s.address }} } @if (s.phone) { · <a [href]="'tel:' + s.phone">{{ s.phone }}</a> }
        </footer>
      </div>
    }`,
  styles: `.brand-bar { background: var(--brand); } .logo { height: 32px; width: auto; border-radius: 4px; background: #fff; }
    :host ::ng-deep .btn-brand { background: var(--brand); border-color: var(--brand); color: #fff; }
    :host ::ng-deep .btn-brand:hover, :host ::ng-deep .btn-brand:disabled { filter: brightness(.92); color: #fff; }
    :host ::ng-deep .text-brand { color: var(--brand); }`,
})
export class PortalShell {
  p = inject(PortalStore);
  private route = inject(ActivatedRoute);
  error = signal<string | null>(null);

  async ngOnInit() {
    this.route.paramMap.subscribe(async (pm) => {
      this.error.set(null);
      try { await this.p.open(pm.get('slug')!); document.title = this.p.store()!.name + ' · Order online'; }
      catch (e) { this.error.set(toApiError(e).status === 404 ? 'This restaurant is not taking online orders' : toApiError(e).message); }
    });
  }
}
