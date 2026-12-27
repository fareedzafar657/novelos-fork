import { expect, test } from "@playwright/test";
import { createBook } from "./helpers";

test("compare a branch, review a bridge, apply only the selected passage and undo", async ({page, request})=>{
  page.setDefaultTimeout(30_000);
  const id=await createBook(request,"Merge review");
  const root=`/api/projects/${id}`;
  const original="The watch began.\n\nThe town slept.";
  const ch=await (await request.post(root+"/chapters",{data:{text:original}})).json();
  const proposal={point:{chapter:ch.id},revision:0,perspective_revision:0,release_id:null,title:"Dawn"};
  const preview=await (await request.post(root+"/branches/preview",{data:proposal})).json();
  const child=await (await request.post(root+"/branches",{data:{proposal,confirmation:preview.confirmation}})).json();
  const edited=await request.patch(`/api/projects/${child.id}/chapters/1`,{
    data:{text:"The watch ended.\n\nThe town woke.",expected_revision:0},
  });
  expect(edited.ok()).toBeTruthy();
  await page.goto(`/p/${id}/branches`);
  const button=(name:string)=>page.getByRole("button",{name,exact:true});
  await page.getByRole("checkbox",{name:"Dawn",exact:true}).check();
  await button("Compare branches").click();
  await page.getByRole("checkbox",{name:/Dawn .*paragraph 1/}).check();
  await page.getByText("Optional AI bridge").click();
  await button("Request bridge proposal").click();
  await expect(button("Use in adaptation")).toBeVisible();
  const read=async()=> (await (await request.get(root+"/chapters/1")).json()).text;
  expect(await read()).toBe(original);
  await button("Preview selected changes").click();
  await button("Apply reviewed merge").click();
  await expect(page.getByText("Merge applied.",{exact:true})).toBeVisible();
  expect(await read()).toBe("The watch ended.\n\nThe town slept.");
  await button("Review undo").click();
  await button("Undo this merge").click();
  await expect(page.getByText("Merge undone.",{exact:true})).toBeVisible();
  expect(await read()).toBe(original);
});
