import { expect, test } from "@playwright/test";
import { createBook } from "./helpers";
import { readFileSync } from "node:fs";

const itinerary = JSON.parse(readFileSync("components/universes/timeline-example.json","utf8"));

test("preview, narrow and save an independent detour", async ({page,request})=>{
  page.setDefaultTimeout(30_000);
  const id=await createBook(request,"Detour");
  const root=`/api/projects/${id}`;
  for (const [variant,minimum,maximum] of [["main",4680,6120],["detour",3600,4320]] as const) {
    const world=structuredClone(itinerary);
    Object.assign(world.routes[0],{minimum,maximum});
    if(variant==="detour") world.places[0].label="Replacement";
    expect((await request.post(root+"/timeline",{data:{variant,world}})).ok()).toBeTruthy();
  }
  await page.goto(`/p/${id}/branches`);
  const button=(name:string)=>page.getByRole("button",{name,exact:true});
  await page.getByRole("textbox",{name:"Branch title"}).fill("The long road");
  await page.getByRole("combobox",{name:"Fork point"}).selectOption("event/leave");
  await page.getByRole("combobox",{name:"Alternative timeline"}).selectOption("detour");
  await button("Preview impact").click();
  await page.getByRole("checkbox",{name:"places/post"}).uncheck();
  await expect(button("Save as branch")).toHaveCount(0);
  await button("Preview impact").click();
  await page.getByText(/Step 1 .*Exam journey/).click();
  await expect(page.getByText("registration / possible",{exact:true})).toBeVisible();
  await button("Save as branch").click();
  await button("Compare with fork point").click();
  await expect(page.getByText(/Step 1 .*Exam journey/)).toBeVisible();
  const child=page.url().split("/p/")[1].split("/")[0];
  expect(child).not.toBe(id);
  const saved=await (await request.get(`/api/projects/${child}/timeline`)).json();
  expect(saved.world.routes[0].minimum).toBe(3600);
  expect(saved.world.places[0].label).toBe("Reed Post");
  expect((await (await request.get(root+"/timeline")).json()).world.routes[0].minimum).toBe(4680);
  await page.getByRole("link",{name:"parent book"}).click();
  await expect(page.getByRole("link",{name:/The long road/})).toBeVisible();
});
