import { accountPage, type AccountPageProps } from "../account-page";

export const dynamic = "force-dynamic";

export default function Page(props: AccountPageProps) {
  return accountPage("signup", props);
}
