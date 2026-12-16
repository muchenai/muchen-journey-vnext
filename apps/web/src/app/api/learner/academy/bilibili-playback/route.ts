import { NextRequest, NextResponse } from "next/server";
import { courseProxy } from "@/lib/server/course-workspace";

export const dynamic = "force-dynamic";

export function GET(request: NextRequest) {
  const q = request.nextUrl.searchParams;
  const scope = q.get("scope") || "";
  const courseId = q.get("courseId") || "";
  const revision = q.get("revision") || "";
  const materialId = q.get("materialId") || "";
  const episode = q.get("episode");
  if (!["academy", "legacy"].includes(scope) || !/^[a-f0-9-]{36}$/i.test(courseId)
    || !/^[1-9]\d{0,8}$/.test(revision) || !/^[a-zA-Z0-9_-]{1,100}$/.test(materialId)
    || (episode !== null && (!/^[1-9]\d{0,2}$/.test(episode) || Number(episode) > 300))) {
    return NextResponse.json({error:"课程视频参数无效。"}, {status:400});
  }
  const query = new URLSearchParams({scope, courseId, revision, materialId});
  if (episode !== null) query.set("episode", episode);
  return courseProxy(request, "LEARNER", "/api/v1/me/academy/bilibili-playback?" + query);
}
