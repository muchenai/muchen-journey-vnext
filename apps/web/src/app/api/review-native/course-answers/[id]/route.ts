import { proxyContentFile } from "@/lib/server/exploration-material-proxy";

export const dynamic = "force-dynamic";
export async function GET(request: Request, context: {params: Promise<{id:string}>}) {
  const { id } = await context.params;
  if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id)) return new Response(null,{status:404});
  return proxyContentFile(request, "/api/v1/ops/course-workspace/course-answers/" + id, "REVIEWER");
}
export const HEAD = GET;
