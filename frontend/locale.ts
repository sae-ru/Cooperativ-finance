export type LocaleDefinition = {
  code: string;
  label: string;
  messages: Record<string, string>;
  phrases: Record<string, string>;
  values: Record<string, string>;
};

function decodeXml(value: string): string {
  return value
    .replace(/^<!\[CDATA\[([\s\S]*?)\]\]>$/u, "$1")
    .replaceAll("&lt;", "<")
    .replaceAll("&gt;", ">")
    .replaceAll("&quot;", '"')
    .replaceAll("&apos;", "'")
    .replaceAll("&amp;", "&");
}

function attribute(source: string, name: string): string | null {
  const match = source.match(new RegExp(`${name}="([^"]+)"`, "u"));
  return match?.[1] ? decodeXml(match[1]) : null;
}

export function parseLocale(xml: string, path: string): LocaleDefinition {
  const header = xml.match(/<locale\b([^>]*)>/u)?.[1] ?? "";
  const code = attribute(header, "code") ?? path.split(/[\\/]/u).pop()?.replace(/\.xml$/u, "") ?? "ru";
  const label = attribute(header, "label") ?? code.toUpperCase();
  const messages: Record<string, string> = {};
  const phrases: Record<string, string> = {};
  const values: Record<string, string> = {};

  for (const match of xml.matchAll(/<message\b([^>]*)>([\s\S]*?)<\/message>/gu)) {
    const key = attribute(match[1] ?? "", "key");
    if (key) messages[key] = decodeXml((match[2] ?? "").trim());
  }
  for (const match of xml.matchAll(/<phrase\b([^>]*)>([\s\S]*?)<\/phrase>/gu)) {
    const source = attribute(match[1] ?? "", "source");
    if (source) phrases[source] = decodeXml((match[2] ?? "").trim());
  }
  for (const match of xml.matchAll(/<value\b([^>]*)>([\s\S]*?)<\/value>/gu)) {
    const source = attribute(match[1] ?? "", "code");
    if (source) values[source] = decodeXml((match[2] ?? "").trim());
  }

  return { code, label, messages, phrases, values };
}
