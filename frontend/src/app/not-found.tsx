import Link from "next/link";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

export default function NotFound() {
  return (
    <div className="mx-auto max-w-2xl py-16">
      <Card>
        <CardHeader>
          <CardTitle>
            <h1>Page not found</h1>
          </CardTitle>
          <CardDescription>
            There is nothing at this address. It may have moved.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Link href="/">
            <Button>Back to home</Button>
          </Link>
        </CardContent>
      </Card>
    </div>
  );
}
