import { readFile } from "node:fs/promises";
import path from "node:path";
import { redirect } from "next/navigation";
import type { GuildSnapshot } from "@/app/project29/guildGrowthModel";
import { learnerPageRequest } from "@/lib/server/api";

export const dynamic = "force-dynamic";

// Pin the embedded page's inline script and style without allowing arbitrary inline code.
const policy = [
  "default-src 'none'",
  "script-src 'self' 'sha256-R+Lc7H50fcBOrRFIqoYPwHTrbJMdVU6h9x1wnxyvwIE='",
  "style-src 'self' 'sha256-Oga6KW9wLhVOoPeWr0+RUK86G5tTTC/IMd9HT7iL7Fg='",
  "img-src 'self' data: blob:",
  "media-src 'self'",
  "font-src 'self'",
  "base-uri 'none'",
  "form-action 'none'",
  "frame-ancestors 'self'",
].join("; ");

export async function GET(request: Request) {
  if (request.headers.get("sec-fetch-dest") === "document") redirect("/app?view=guild");

  const guild = await learnerPageRequest<GuildSnapshot>("/api/v1/me/guild");
  if (guild.joinedGuild !== "multimodal" || !guild.halls.some(hall => hall.id === "multimodal" && hall.joined)) {
    redirect("/app?view=guild");
  }

  const html = await readFile(path.join(process.cwd(), "src/app/guild/multimodal/enter/index.html"), "utf8");
  return new Response(html, { headers: {
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "private, no-store",
    "Content-Security-Policy": policy,
  } });
}
