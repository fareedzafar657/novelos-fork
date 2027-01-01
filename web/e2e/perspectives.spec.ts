import { expect, test } from "@playwright/test";
import { createBook } from "./helpers";

test("compare trust and preview a scoped line", async ({page,request}) => {
  page.setDefaultTimeout(25_000);
  const id=await createBook(request,"Witnesses");
  const root=`/api/projects/${id}`;
  const ch=await (await request.post(root+"/chapters",{data:{text:"Why?"}})).json();
  const events=["gate","meeting"].map((name,i)=>({id:name,label:name,chapter:ch.id,
    revision:ch.revision,evidence:"notes",earliest:`0012-10-11T1${i}:00`}));
  expect((await request.post(root+"/timeline",{data:{world:{events}}})).ok()).toBeTruthy();
  await page.goto(`/p/${id}/characters`);
  const field=(name:string)=>page.getByLabel(name,{exact:true});
  const combo=(name:string)=>page.getByRole("combobox",{name,exact:true});
  for (const [at,value] of [["gate","-2"],["meeting","3"]]) {
    await combo("At event").selectOption(at);
    await page.locator('input[name="observer"]').fill("Nao");
    await combo("Record type").selectOption("relationship");
    await field("Toward").fill("Rin");
    await combo("Layer").selectOption("perceived");
    await field("Strength (-5 to 5)").fill(value);
    await field("Character cue").fill("Watchful");
    await field("Evidence or turning point (author only)").fill("Kept a promise");
    await page.getByRole("checkbox",{name:/Allow this cue/}).check();
    await page.getByRole("button",{name:"Save record"}).click();
    await expect(page.getByText("perceived trust / "+value,{exact:true})).toBeVisible();
  }
  await combo("Compare from").selectOption("gate");
  await expect(page.getByText("perceived trust / -2 to 3")).toBeVisible();
  await page.getByRole("link",{name:"Chapter 1",exact:true}).click();
  await expect(page.locator(".prose-book")).toHaveText("Why?");
  await page.locator(".prose-book").press("Control+End");
  await combo("Writing mode").selectOption("copilot");
  await field("Character perspective").check();
  await combo("Dialogue event").selectOption("meeting");
  await field("speaker").fill("Nao");
  await field("listener").fill("Rin");
  await page.getByRole("button",{name:"Suggest dialogue"}).click();
  await expect(page.getByRole("region",{name:"Writing preview"})).toBeVisible();
});
