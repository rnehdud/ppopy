import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import {expect,it} from 'vitest';
import MemberKbPanel from './MemberKbPanel';
import type {MemberKbClient} from './memberKbReview';

const flow=JSON.parse(readFileSync(resolve(process.cwd(),'../docs/launch_evidence/ledger/P3-A05-consumer-cleansing-questions-20261112/synthetic-http-flow.json'),'utf8'));
it('replays the actual consumer friction question without a special-tool survey, then saves and reopens',async()=>{
  expect(flow.data_kind).toBe('disposable_PG17_synthetic_fixture_consumer_action_policy_v3');
  const commands:string[]=[];
  const client:MemberKbClient=async(_,p)=>{
    commands.push(String(p.command));
    if(p.command==='session')return flow.first;
    if(p.command==='answer'){expect(p.path).toMatch(/method\.friction$/);return flow.answered;}
    if(p.command==='finish')return flow.completed;
    if(p.command==='list_summaries')return {records:[{operation_ref:flow.first.operation_ref,collected_at:'2026-11-12T00:00:00Z'}]};
    if(p.command==='read')return flow.reopened;
    throw Error('Unexpected request');
  };
  render(<MemberKbPanel client={client} navigation={{operation:flow.first.operation_ref}} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.click(screen.getByText('결과 확인'));
  expect(await screen.findByRole('heading',{name:flow.first.display.questions[0].text})).toBeVisible();
  expect(screen.getAllByRole('region',{name:'현재 질문'})).toHaveLength(1);
  expect(screen.queryByText(/스펀지|세안 브러시|무엇을 사용해 세안/)).toBeNull();
  expect(screen.getByRole('button',{name:'부드럽게'})).toBeVisible();
  expect(screen.getByRole('button',{name:'강하게'})).toBeVisible();
  fireEvent.click(screen.getByRole('button',{name:'건너뛰기'}));
  fireEvent.click(await screen.findByRole('button',{name:'점검 저장'}));
  await screen.findByText('저장했어요.');
  fireEvent.click(screen.getByRole('button',{name:'저장한 점검 보기'}));
  fireEvent.click(await screen.findByRole('button',{name:/11월.*상세/}));
  await waitFor(()=>expect(commands.at(-1)).toBe('read'));
  expect(commands).toEqual(['session','answer','finish','list_summaries','read']);
  expect(flow.reopened.result).toEqual(flow.answered.display);
});
