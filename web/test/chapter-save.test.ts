import { afterEach, expect, test, vi } from "vitest";
import { ApiError } from "@/lib/api";
import { bookApi, type Chapter } from "@/lib/api/book";
import { ChapterSave, type SaveView } from "@/lib/chapter-save";

const chapter = { id: "c", number: 1, text: "before", revision: 0, doc: {} } as Chapter;
function open() {
  const views: SaveView[] = [];
  const saver = new ChapterSave("book", 1, v => views.push(v), vi.fn());
  saver.receive(chapter);
  return { saver, latest: () => views.at(-1)! };
}

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
  vi.useRealTimers();
});

test("serializes edits and keeps the latest recovery copy until the final acknowledgment", async () => {
  const { saver } = open();
  let reply!: (c: Chapter) => void;
  const send = vi.spyOn(bookApi, "updateChapter")
    .mockImplementationOnce(() => new Promise(resolve => { reply = resolve; }))
    .mockResolvedValueOnce({ ...chapter, revision: 2, text: "later" });
  saver.queue({ text: "first" });
  const saving = saver.flush();
  saver.receive({ ...chapter, revision: 20 });
  saver.queue({ text: "later" });
  expect(saver.flush()).toBe(saving);
  expect(send).toHaveBeenCalledTimes(1);
  expect(localStorage.getItem(localStorage.key(0)!)).toContain("later");
  reply({ ...chapter, text: "first", revision: 1 });
  expect((await saving).expected_revision).toBe(2);
  expect(send.mock.calls[1][2]).toMatchObject({ text: "later", expected_revision: 1 });
  expect(localStorage.length).toBe(0);
});

test("a lost reply retries with the exact same token and body", async () => {
  const send = vi.spyOn(bookApi, "updateChapter").mockRejectedValueOnce(Error("offline"))
    .mockResolvedValueOnce({ ...chapter, revision: 1 });
  const { saver } = open();
  saver.queue({ text: "local" });
  await expect(saver.flush()).rejects.toThrow();
  await saver.flush();
  expect(send.mock.calls[1][2]).toEqual(send.mock.calls[0][2]);
  expect(localStorage.length).toBe(0);
});

test("closing during retry recovers rich edits for review without a silent save", async () => {
  vi.useFakeTimers();
  const send = vi.spyOn(bookApi, "updateChapter").mockRejectedValueOnce(Error("offline"));
  const { saver } = open();
  const patch = { text: "雪🌲", doc: { type: "doc", content: [] } };
  saver.queue(patch);
  await expect(saver.flush()).rejects.toThrow();
  const reopened = open();
  expect(reopened.latest().review?.patch).toEqual(patch);
  expect(send).toHaveBeenCalledTimes(1);
  reopened.saver.resolve(false);
  expect(localStorage.length).toBe(0);
});

test("conflict stops retries and requires explicit guarded recovery", async () => {
  vi.useFakeTimers();
  const send = vi.spyOn(bookApi, "updateChapter").mockRejectedValueOnce(new ApiError(409, "changed"))
    .mockResolvedValueOnce({ ...chapter, revision: 3, text: "local" });
  vi.spyOn(bookApi, "chapter").mockResolvedValue({ ...chapter, revision: 2, text: "server" });
  const { saver, latest } = open();
  saver.queue({ text: "local" });
  await expect(saver.flush()).rejects.toThrow();
  await vi.advanceTimersByTimeAsync(60000);
  expect(send).toHaveBeenCalledTimes(1);
  expect(latest().chapter?.text).toBe("server");
  expect(latest().review?.patch.text).toBe("local");
  saver.resolve(true);
  await saver.flush();
  expect(send.mock.calls[1][2]).toMatchObject({ preserve_previous: true, expected_revision: 2, text: "local" });
});

test("storage failure is visible and does not prevent a server save", async () => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw Error("quota"); });
  vi.spyOn(bookApi, "updateChapter").mockResolvedValue({ ...chapter, revision: 1 });
  const { saver, latest } = open();
  saver.queue({ title: "Title" });
  expect(latest().unsafe).toBe(true);
  await saver.flush();
  expect(latest().state).toBe("saved");
});


test("reopening after a lost acknowledgment reconciles the saved values without a new write", async () => {
  vi.useFakeTimers();
  const send = vi.spyOn(bookApi, "updateChapter").mockRejectedValueOnce(Error("reply lost"));
  const { saver } = open();
  saver.queue({ text: "acknowledged" });
  await expect(saver.flush()).rejects.toThrow();
  const views: SaveView[] = [];
  const reopened = new ChapterSave("book", 1, v => views.push(v), vi.fn());
  reopened.receive({ ...chapter, revision: 1, text: "acknowledged" });
  expect(views.at(-1)?.review).toBeUndefined();
  expect(localStorage.length).toBe(0);
  expect(send).toHaveBeenCalledTimes(1);
});
