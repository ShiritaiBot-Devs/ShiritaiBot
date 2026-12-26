import type { Currency, Statistics } from "../api/types";
import { formatNumber } from "./utils";

const CURRENCY_SYMBOL: Record<Currency, string> = { USD: "$", CNY: "¥" };
export const CURRENCY_STORAGE_KEY = "shiritaibot.cost-currency";

export function savedCurrency(): Currency {
  try {
    return localStorage.getItem(CURRENCY_STORAGE_KEY) === "CNY" ? "CNY" : "USD";
  } catch {
    return "USD";
  }
}

export function formatCost(value: number, currency?: Currency): string {
  const symbol = currency ? CURRENCY_SYMBOL[currency] : "";
  if (value > 0 && value < 0.000001) return `<${symbol}0.000001`;
  return (
    symbol +
    formatNumber(value, {
      minimumFractionDigits: 2,
      maximumFractionDigits: 6,
    })
  );
}

export function formatRate(value: number | null): string {
  return value === null ? "—" : (value * 100).toFixed(1) + "%";
}

export function convertedCost(
  value: number,
  source: Currency,
  target: Currency,
  rate: number | null,
): string {
  if (source === target || rate === null) return formatCost(value, source);
  return formatCost(target === "CNY" ? value * rate : value / rate, target);
}

export function totalCost(
  costs: Statistics["costs"],
  currency: Currency,
  rate: number | null,
): string {
  if (rate !== null && Object.keys(costs).length) {
    const total =
      currency === "CNY"
        ? (costs.CNY ?? 0) + (costs.USD ?? 0) * rate
        : (costs.USD ?? 0) + (costs.CNY ?? 0) / rate;
    return formatCost(total, currency);
  }
  const parts = (Object.keys(CURRENCY_SYMBOL) as Currency[])
    .filter((currency) => costs[currency] !== undefined)
    .map((currency) => formatCost(costs[currency]!, currency));
  return parts.length ? parts.join(" + ") : "—";
}
