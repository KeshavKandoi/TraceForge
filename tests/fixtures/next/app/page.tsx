export const dynamic = "force-dynamic";

export default async function Page() {
  const response = await fetch(process.env.FIXTURE_DOWNSTREAM!, { cache: "no-store" });
  return <main>Rendered on the server: {await response.text()}</main>;
}
