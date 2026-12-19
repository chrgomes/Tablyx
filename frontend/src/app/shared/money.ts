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

/** Canada has no pennies: a cash total is rounded to the nearest 5 cents (1-2 down, 3-4 up, 6-7 down, 8-9 up).
 *  Must match payments.service.cash_round on the server. Card and online payments are never rounded. */
export function cashRound(cents: number): number {
  const r = ((cents % 5) + 5) % 5;
  return r <= 2 ? cents - r : cents + (5 - r);
}
