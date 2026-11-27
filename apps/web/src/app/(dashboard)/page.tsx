import { redirect } from "next/navigation";

/** Home is Today (R1.4): the day's planned posts. The former dashboard is at /overview. */
export default function HomePage() {
  redirect("/today");
}
