import { Pipe, PipeTransform } from '@angular/core';

const fmt = new Intl.NumberFormat('en-CA', { style: 'currency', currency: 'CAD' });

export function formatCents(cents: number | null | undefined): string {
  return cents === null || cents === undefined ? '' : fmt.format(cents / 100);
}

/** Dollars (as typed in a form) to integer cents, avoiding float drift. */
export function toCents(dollars: number | string | null | undefined): number {
  if (dollars === null || dollars === undefined || dollars === '') return 0;
  return Math.round(Number(dollars) * 100);
}

export function toDollars(cents: number | null | undefined): number | null {
  return cents === null || cents === undefined ? null : cents / 100;
}

@Pipe({ name: 'money' })
export class MoneyPipe implements PipeTransform {
  transform(cents: number | null | undefined): string { return formatCents(cents); }
}
