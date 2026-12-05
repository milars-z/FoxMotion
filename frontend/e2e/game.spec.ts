import { test, expect } from "@playwright/test";

test("角色生成、编辑与角色包", async ({ page }) => {
  await page.goto("/?studio=game");
  await page.getByLabel("新项目名称").fill("游戏验收");
  await page.getByRole("button", { name: "新建项目", exact: true }).click();
  await page.getByLabel("名称", { exact: true }).fill("测试法师");
  await page.getByRole("button", { name: "保存档案" }).click();
  const png = await page.evaluate(() => {
    const c = document.createElement("canvas");
    c.width = 48;
    c.height = 48;
    const p = c.getContext("2d")!;
    p.fillStyle = "lime";
    p.fillRect(0, 0, 48, 48);
    p.fillStyle = "navy";
    p.fillRect(16, 10, 12, 32);
    return c.toDataURL().split(",")[1];
  });
  await page.locator("input[type=file]").setInputFiles({
    name: "fixture.png",
    mimeType: "image/png",
    buffer: Buffer.from(png, "base64"),
  });
  await expect(page.getByAltText("fixture.png")).toBeVisible();
  await page.getByLabel("动作描述", { exact: true }).fill("原地轻轻呼吸");
  await page.getByRole("button", { name: "生成动画与游戏资产" }).click();
  await expect(
    page.getByRole("button", { name: "保存时间轴为新版本" }),
  ).toBeVisible({ timeout: 40000 });
  await page.getByRole("button", { name: "下一帧", exact: true }).click();
  await page.getByRole("button", { name: "删除此帧" }).click();
  await page.getByLabel("此帧事件").fill("起步");
  const createVersion = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.url().endsWith("/process"),
  );
  await page.getByRole("button", { name: "保存时间轴为新版本" }).click();
  const { id } = await (await createVersion).json();
  await expect(
    page.getByRole("link", { name: "下载完整资产包" }),
  ).toHaveAttribute("href", `/api/game/assets/${id}/asset.zip`, {
    timeout: 30000,
  });
  await expect(page.getByRole("button", { name: "人工验收通过" })).toBeVisible({
    timeout: 30000,
  });
  await page.getByRole("button", { name: "人工验收通过" }).click();
  const link = page.getByRole("link", { name: "导出已验收角色包" });
  await expect(link).toBeVisible();
  const result = await page.request.get((await link.getAttribute("href"))!);
  expect(result.ok()).toBeTruthy();
  expect((await result.body()).subarray(0, 2).toString()).toBe("PK");
});
