import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ConnectionStatus, TaskRouting } from "@/components/settings/task-routing";
import { settingsApi, type Connection, type ProviderInfo } from "@/lib/api/settings";

const cli: ProviderInfo = {
  id: "codex_cli", label: "Codex login", description: "", fields: [], needs_key: false,
  default_base_url: "", default_model: "", help_url: "",
  operations: { text: true, streaming: "native", models: "unsupported", model_override: true, login_check: true,
    temperature: false, context_tokens: null, vision: "unsupported", ocr: "unsupported", embeddings: "unsupported" },
};
const conn: Connection = {
  id: "c1", provider: cli.id, label: cli.label, base_url: "", default_model: "", is_default: false,
  has_key: false, key_last4: "", created_at: "",
  diagnostics: { detection: "installed", credential: "none_saved", login: "unchecked", model: "provider_default",
    request: "untested", tested_model: "" },
};

afterEach(() => vi.restoreAllMocks());

test("detecting a CLI does not check sign-in or run a model", async () => {
  const login = vi.spyOn(settingsApi, "loginStatus").mockResolvedValue({ login: "signed_out" });
  const testRequest = vi.spyOn(settingsApi, "test");
  render(<QueryClientProvider client={new QueryClient()}><ConnectionStatus conn={conn} provider={cli} /></QueryClientProvider>);
  expect(screen.getByText(/CLI installed/)).toHaveTextContent("Sign-in unchecked");
  expect(login).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Check sign-in" }));
  expect(await screen.findByText("codex login")).toBeVisible();
  expect(screen.getByText(/CLI installed/)).toHaveTextContent("Last request · untested");
  expect(testRequest).not.toHaveBeenCalled();
});

test("task models are selectable without discovery or a live prompt", async () => {
  const route = { task: "draft", provider: "", model: "" };
  vi.spyOn(settingsApi, "tasks").mockResolvedValue([route]);
  const save = vi.spyOn(settingsApi, "saveTask").mockImplementation(async row => [row]);
  const models = vi.spyOn(settingsApi, "models");
  render(<QueryClientProvider client={new QueryClient()}>
    <TaskRouting connections={[conn]} providers={[cli]} />
  </QueryClientProvider>);
  fireEvent.change(await screen.findByLabelText(/Text connection/), { target: { value: cli.id } });
  fireEvent.change(screen.getByLabelText("Model override"), { target: { value: "custom" } });
  expect(screen.getByText(/Vision/)).toHaveTextContent("Vision · unsupported");
  fireEvent.click(screen.getByRole("button", { name: "Save task default" }));
  await waitFor(() => expect(save).toHaveBeenCalledWith({ task: "draft", provider: cli.id, model: "custom" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Save task default" })).toBeDisabled());
  expect(screen.getByLabelText("Model override")).toHaveValue("custom");
  expect(models).not.toHaveBeenCalled();
});
