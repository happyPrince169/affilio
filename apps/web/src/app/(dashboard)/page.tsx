import { redirect } from "next/navigation";

/** Home is Today (R1.4): what needs attention and the day's planned posts. */
export default function HomePage() {
  redirect("/today");
}
