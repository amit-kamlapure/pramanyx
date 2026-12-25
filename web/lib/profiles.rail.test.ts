import { expect, it } from "vitest";
import { makeProfile, railSections } from "./profiles";

it("keeps private history authorization independent of navigation", () => {
  const profile = {...makeProfile(), sections:[{label:"Work",items:["home","conversations"]}]};
  expect(railSections(profile,new Set(["conversations"]))[0].items).toEqual(["home"]);
  expect(profile.sections[0].items).toEqual(["home","conversations"]);
  expect(railSections(profile,new Set())).toEqual(profile.sections);
});
