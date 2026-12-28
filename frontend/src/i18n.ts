import i18n from "i18next";
import { initReactI18next } from "react-i18next";

import type { LocaleDefinition } from "../locale";

const localeFiles = import.meta.glob<LocaleDefinition>("../../lang/*.xml", {
  eager: true,
  import: "default",
});
export const locales = Object.values(localeFiles)
  .sort((left, right) => left.code.localeCompare(right.code));

if (!locales.some((locale) => locale.code === "ru")) {
  throw new Error("The required lang/ru.xml locale is missing");
}

const resources = Object.fromEntries(
  locales.map((locale) => [locale.code, { translation: locale.messages }]),
);

function preferredLanguage(): string {
  if (typeof window === "undefined") return "ru";
  const stored = window.localStorage.getItem("coop.language");
  if (stored && locales.some((locale) => locale.code === stored)) return stored;
  const browserLanguage = window.navigator.language.toLowerCase().split("-")[0] ?? "ru";
  return locales.some((locale) => locale.code === browserLanguage) ? browserLanguage : "ru";
}

void i18n.use(initReactI18next).init({
  resources,
  lng: preferredLanguage(),
  fallbackLng: "ru",
  keySeparator: false,
  interpolation: { escapeValue: false },
  initAsync: false,
  returnNull: false,
});

export function setInterfaceLanguage(code: string): void {
  if (!locales.some((locale) => locale.code === code)) return;
  window.localStorage.setItem("coop.language", code);
  document.documentElement.lang = code;
  window.location.reload();
}

export function getPhraseMap(code = i18n.resolvedLanguage ?? i18n.language): Record<string, string> {
  return locales.find((locale) => locale.code === code)?.phrases ?? {};
}

export function getValueMap(code = i18n.resolvedLanguage ?? i18n.language): Record<string, string> {
  return locales.find((locale) => locale.code === code)?.values ?? {};
}

document.documentElement.lang = i18n.resolvedLanguage ?? i18n.language;

export default i18n;
