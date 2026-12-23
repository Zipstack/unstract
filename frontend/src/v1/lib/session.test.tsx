import { render, screen } from "@testing-library/react";
import { DEFAULT_SESSION, renderV1, toV1Session } from "@v1/test";
import { describe, expect, it } from "vitest";
import { useOptionalSession } from "./session";

function Who() {
  const session = useOptionalSession();
  return <p>{session ? JSON.stringify(session) : "guest"}</p>;
}

describe("useOptionalSession", () => {
  it("gives null for a guest, without throwing", () => {
    renderV1(<Who />, { session: null });
    expect(screen.getByText("guest")).toBeInTheDocument();
  });

  it("gives null outside any SessionProvider", () => {
    render(<Who />);
    expect(screen.getByText("guest")).toBeInTheDocument();
  });

  it("gives the session when signed in", () => {
    renderV1(<Who />);
    expect(
      screen.getByText(JSON.stringify(toV1Session(DEFAULT_SESSION))),
    ).toBeInTheDocument();
  });
});
