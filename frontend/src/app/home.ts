import { Component } from '@angular/core';
import { RouterLink } from '@angular/router';

@Component({
  selector: 'app-home',
  imports: [RouterLink],
  template: `
    <div class="min-vh-100 d-flex align-items-center bg-body-tertiary">
      <div class="container" style="max-width: 760px">
        <h1 class="display-6 fw-semibold mb-1"><i class="bi bi-shop me-2 text-primary"></i>Restaurant POS</h1>
        <p class="text-secondary mb-4">Choose how this device is used.</p>
        <div class="row g-3">
          <div class="col-md-6">
            <a routerLink="/pos" class="card h-100 text-decoration-none shadow-sm">
              <div class="card-body p-4">
                <i class="bi bi-tablet-landscape fs-1 text-primary"></i>
                <h2 class="h5 mt-2">Point of sale</h2>
                <p class="text-secondary mb-0">Take orders on a registered terminal with your staff PIN.</p>
              </div>
            </a>
          </div>
          <div class="col-md-6">
            <a routerLink="/kds" class="card h-100 text-decoration-none shadow-sm">
              <div class="card-body p-4">
                <i class="bi bi-display fs-1 text-primary"></i>
                <h2 class="h5 mt-2">Kitchen display</h2>
                <p class="text-secondary mb-0">Tickets by station, timers, bump and recall. No PIN needed.</p>
              </div>
            </a>
          </div>
          <div class="col-md-6">
            <a routerLink="/expo" class="card h-100 text-decoration-none shadow-sm">
              <div class="card-body p-4">
                <i class="bi bi-grid-3x3-gap fs-1 text-primary"></i>
                <h2 class="h5 mt-2">Expo display</h2>
                <p class="text-secondary mb-0">Whole orders across stations; hands orders over when everything is up.</p>
              </div>
            </a>
          </div>
          <div class="col-md-6">
            <a routerLink="/board" class="card h-100 text-decoration-none shadow-sm">
              <div class="card-body p-4">
                <i class="bi bi-tv fs-1 text-primary"></i>
                <h2 class="h5 mt-2">Pickup board</h2>
                <p class="text-secondary mb-0">Customer-facing "Now ready" screen for takeout orders.</p>
              </div>
            </a>
          </div>
          <div class="col-md-6">
            <a routerLink="/admin" class="card h-100 text-decoration-none shadow-sm">
              <div class="card-body p-4">
                <i class="bi bi-gear-wide-connected fs-1 text-primary"></i>
                <h2 class="h5 mt-2">Back office</h2>
                <p class="text-secondary mb-0">Menus, staff, locations, devices, tables and orders.</p>
              </div>
            </a>
          </div>
        </div>
      </div>
    </div>`,
})
export class Home {}
