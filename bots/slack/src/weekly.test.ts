import type { Chat, Message, Thread } from "chat";
import { describe, expect, it, vi } from "vitest";
import { weeklyClient } from "./weekly.js";

function setup() {
  const send = vi.fn(async (_url: unknown, _options?: RequestInit) => new Response(null, { status: 202 }));
  const weekly = weeklyClient({id:"test", team_id:"TEAM"}, "http://local/", {PRAMANYX_RUNTIME_KEY:"runtime"}, send);
  const thread = {isDM: true, id:"slack:D123:", post:vi.fn()} as unknown as Thread;
  const message = {raw:{team:"TEAM",channel:"D123",ts:"1700000000.123"}, author:{userId:"U123"}} as Message;
  const onAction = vi.fn();
  weekly.listen({onAction} as unknown as Chat);
  const click = (channel="D123", team="TEAM", messageId="1700000001.456") => onAction.mock.calls[0][1]({
    actionId:"weekly_date", user:{userId:"U123"}, messageId, thread,
    raw:{team:{id:team}, container:{channel_id:channel, message_ts:"1700000001.456"},
      actions:[{action_id:"weekly_date", block_id:"weekly."+"a".repeat(32)+".2", selected_date:"2026-12-17"}]},
  });
  return {weekly, message, thread, send, click, onAction};
}

describe("private executive briefing", () => {
  it("binds the Collab action to the DM and installation, never forwards chart contents", async () => {
    const {send,thread,onAction} = setup();
    const handle = onAction.mock.calls[0][1];
    const value = "a".repeat(32)+".answer.bbbbbbbb";
    for (const [team,channel] of [["TEAM","C123"],["OTHER","D123"],["TEAM","D123"]]) {
      await handle({actionId:"collab_continue", user:{userId:"U123"}, messageId:"1700000001.456", thread,
        raw:{team:{id:team},channel:{id:channel},message:{ts:"1700000001.456", text:"private"},
          actions:[{action_id:"collab_continue",value}]}});
    }
    expect(send).toHaveBeenCalledTimes(1);
    const [url,options] = send.mock.calls[0];
    expect(url).toBe("http://local/slack-bots/test/continue");
    expect(JSON.parse(String(options?.body))).toEqual({team:"TEAM",channel:"D123",ts:"1700000001.456",user:"U123",value});
  });

  it("sends only the selected option reference and rejects unknown action groups", async () => {
    const {send,thread,onAction} = setup();
    const handle = onAction.mock.calls[0][1];
    for (const group of ["unknown","filter"]) {
      await handle({actionId:"weekly_channel", user:{userId:"U123"}, messageId:"1700000001.456", thread,
        raw:{team:{id:"TEAM"},channel:{id:"D123"},message:{ts:"1700000001.456"},
          actions:[{action_id:"weekly_channel",block_id:"weekly."+"a".repeat(32)+".3."+group,
            selected_option:{value:"1",text:"untrusted"}}]}});
    }
    expect(send).toHaveBeenCalledTimes(1);
    expect(JSON.parse(String(send.mock.calls[0][1]?.body))).toMatchObject({revision:3,action:"channel",value:"1"});
    expect(String(send.mock.calls[0][1]?.body)).not.toContain("untrusted");
  });

  it("only claims the weekly command and attests the actual writer, DM and date", async () => {
    const {weekly, thread, message, send} = setup();
    expect(await weekly.command(thread, message, "what drove revenue?")).toBe(false);
    expect(await weekly.command(thread, message, "Weekly briefing ending 2026-12-20")).toBe(true);
    expect(send).toHaveBeenCalledTimes(1);
    const [url, options] = send.mock.calls[0];
    expect(url).toBe("http://local/slack-bots/test/weekly");
    expect(options?.headers).toMatchObject({"x-pramanyx-runtime-key":"runtime"});
    expect(JSON.parse(String(options?.body))).toEqual({action:"start", user:"U123", channel:"D123",
      team:"TEAM", ts:"1700000000.123", selected:"2026-12-20"});
  });

  it("uses selected_date from the Slack payload even without a generic action value", async () => {
    const {click,send} = setup();
    await click();
    expect(JSON.parse(String(send.mock.calls[0][1]?.body))).toEqual({action:"date",user:"U123",
      channel:"D123",team:"TEAM",ts:"1700000001.456",card:"a".repeat(32),revision:2,selected:"2026-12-17"});
  });

  it("never submits from a shared channel, wrong installation or mismatched message", async () => {
    const {weekly,thread,message,send,click} = setup();
    await weekly.command({...thread, isDM:false} as Thread,message,"weekly briefing");
    await click("C123");
    await click("D123","T999");
    await click("D123","TEAM","1700000002.000");
    expect(send).not.toHaveBeenCalled();
    expect(thread.post).toHaveBeenCalledWith(expect.stringContaining("direct message"));
  });

  it("offers linking help without disclosing the service response", async () => {
    const {weekly,thread,message,send} = setup();
    send.mockResolvedValueOnce(new Response("sensitive", {status:403}));
    await weekly.command(thread,message,"weekly executive briefing");
    expect(thread.post).toHaveBeenCalledWith(expect.stringContaining("Your Slack account"));
    expect(thread.post).not.toHaveBeenCalledWith(expect.stringContaining("sensitive"));
  });
});
