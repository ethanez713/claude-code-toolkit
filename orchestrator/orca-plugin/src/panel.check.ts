import { defineCheck, hostError } from 'orca/testing'
import { sample } from './fixtures'

export default defineCheck({
  full: { requests: { 'board.get': () => sample } },
  empty: { requests: { 'board.get': () => ({ items: [], waiting: 0 }) } },
  broken: {
    requests: {
      'board.get': () => {
        throw hostError('action_failed', 'orch did not answer: no such distribution')
      }
    }
  }
})
