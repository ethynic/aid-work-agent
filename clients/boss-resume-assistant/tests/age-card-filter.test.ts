import test from 'node:test'
import assert from 'node:assert/strict'
import {
  matchesAgeFilter,
  parseCandidateAge,
  validateAgeRangeFilter,
  type CandidateCardInfo,
} from '../src/main/boss/LoadedCandidateNavigation.js'
import { buildResumeContinuation } from '../src/main/operations/bossResumeBatch.js'

function cardInfo(base_info: string | null): CandidateCardInfo {
  return {
    base_info,
    salary: null,
    expectation: null,
    work_experience: [],
    education: [],
    tags: [],
    advantage: null,
  }
}

test('parseCandidateAge：从卡片 base_info 解析整数年龄', () => {
  assert.equal(parseCandidateAge(cardInfo('28岁 | 5年 | 本科 | 离职-随时到岗')), 28)
  assert.equal(parseCandidateAge(cardInfo('本科 | 35岁 | 10年以上')), 35)
  assert.equal(parseCandidateAge(cardInfo('24 岁')), 24)
  assert.equal(parseCandidateAge(cardInfo('5年 | 本科')), null)
  assert.equal(parseCandidateAge(cardInfo(null)), null)
  assert.equal(parseCandidateAge(null), null)
})

test('matchesAgeFilter：未设置年龄筛选直接通过；设置后按范围精确匹配，无年龄不通过', () => {
  assert.equal(matchesAgeFilter(22, undefined), true)
  assert.equal(matchesAgeFilter(null, undefined), true)

  assert.equal(matchesAgeFilter(25, { min: 25, max: 35 }), true)
  assert.equal(matchesAgeFilter(30, { min: 25, max: 35 }), true)
  assert.equal(matchesAgeFilter(35, { min: 25, max: 35 }), true)
  assert.equal(matchesAgeFilter(24, { min: 25, max: 35 }), false)
  assert.equal(matchesAgeFilter(36, { min: 25, max: 35 }), false)
  assert.equal(matchesAgeFilter(null, { min: 25, max: 35 }), false)

  assert.equal(matchesAgeFilter(50, { min: 25, max: null }), true)
  assert.equal(matchesAgeFilter(24, { min: 25, max: null }), false)
  assert.equal(matchesAgeFilter(20, { max: 30 }), true)
  assert.equal(matchesAgeFilter(31, { max: 30 }), false)
})

test('validateAgeRangeFilter：校验合法与非法年龄范围', () => {
  assert.equal(validateAgeRangeFilter({ min: 25, max: 35 }), null)
  assert.equal(validateAgeRangeFilter({ min: 25, max: null }), null)
  assert.equal(validateAgeRangeFilter({ max: 40 }), null)
  assert.notEqual(validateAgeRangeFilter({}), null)
  assert.notEqual(validateAgeRangeFilter({ min: 35, max: 25 }), null)
  assert.notEqual(validateAgeRangeFilter({ min: 15, max: 30 }), null)
  assert.notEqual(validateAgeRangeFilter({ min: 25, extra: 1 }), null)
})

test('buildResumeContinuation：透传 age 到下一批续筛参数', () => {
  const cont = buildResumeContinuation(['张三'], [], '前端工程师', 'limit_reached', { min: 25, max: 35 })
  assert.equal(cont.available, true)
  assert.deepEqual(cont.arguments, {
    exclude_names: ['张三'],
    expected_job_name: '前端工程师',
    age: { min: 25, max: 35 },
  })
})
