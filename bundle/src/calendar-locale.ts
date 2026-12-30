// A calendar in the locale of the theme: its months and days as that locale
// writes them, and the day a week starts on. What it says besides those are
// the theme's own words.

import type { DayPickerProps } from "react-day-picker";

import { locale, t } from "./theme";

// The first day of a week, where 0 is Sunday. Not every browser knows, and
// for one that does not it is Monday but in the places that begin on Sunday.
const FROM_SUNDAY = /^(en|en-US|en-CA|en-AU|es-MX|pt-BR|ja|ko|he|hi|th|zh-TW)(-|$)/i;
export function weekStart(tag: string): 0 | 1 | 2 | 3 | 4 | 5 | 6 {
  const at = new Intl.Locale(tag) as Intl.Locale & { getWeekInfo?: () => { firstDay: number }; weekInfo?: { firstDay: number } };
  const first = (at.getWeekInfo?.() ?? at.weekInfo)?.firstDay;
  if (first !== undefined) return (first % 7) as 0;
  return FROM_SUNDAY.test(tag) && !/^en-(?!US|CA|AU)/i.test(tag) ? 0 : 1;
}

// The days of the week as the head of a column has room for: two letters,
// or what the locale has for short where two do not tell the days apart.
export function weekdays(tag: string): string[] {
  const short = [...Array(7).keys()].map((d) => new Intl.DateTimeFormat(tag, { weekday: "short" }).format(new Date(2026, 1, 1 + d)));
  const two = short.map((name) => Array.from(name).slice(0, 2).join(""));
  return new Set(two).size === 7 ? two : short;
}

// The locale for the days of this calendar, whose months are the western
// ones. One that counts in months of its own would name another month above
// them. The years of one that only counts those from elsewhere are its own.
export function western(tag: string): string {
  const own = new Intl.DateTimeFormat(tag).resolvedOptions().calendar;
  return ["gregory", "buddhist", "japanese", "roc"].includes(own) ? tag : new Intl.Locale(tag, { calendar: "gregory" }).toString();
}

export function inLocale(): Pick<DayPickerProps, "weekStartsOn" | "formatters" | "labels"> {
  const tag = western(locale());
  const heads = weekdays(tag);
  const month = (date: Date) => new Intl.DateTimeFormat(tag, { month: "long", year: "numeric" }).format(date);
  return {
    weekStartsOn: weekStart(tag),
    formatters: { formatCaption: month, formatWeekdayName: (date) => heads[date.getDay()] },
    labels: {
      labelGrid: month,
      labelNav: () => t("navigation"),
      labelNext: () => t("next"),
      labelPrevious: () => t("previous"),
      labelWeekday: (date) => new Intl.DateTimeFormat(tag, { weekday: "long" }).format(date),
      labelDayButton: (date) => new Intl.DateTimeFormat(tag, { dateStyle: "full" }).format(date),
    },
  };
}
