import {expect,it} from 'vitest';
import {parseTiming} from './afaTimingReview';
it('retains only bounded numeric metrics and drops arbitrary descriptions and identities',()=>{
 expect(parseTiming('db;dur=100.25;desc="32", account;desc="member-123", auth;dur=20, kms;dur=2;desc="1"')).toEqual({db:{ms:100.25,count:32},auth:{ms:20,count:0},kms:{ms:2,count:1}});
 expect(parseTiming('db;dur=999999999999, total;dur=NaN, kms;dur=-1, work;desc="secret"')).toEqual({});
 expect(parseTiming('x'.repeat(4097))).toEqual({});
});
