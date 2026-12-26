// Playwright's ID includes the project, relative file and complete test title.
const {relative, sep} = require('node:path')
const {writeFileSync} = require('node:fs')

module.exports = class BrowserInventory {
  finished = []
  skipped = []

  onBegin(config, suite) {
    this.cases = suite.allTests().map(test => {
      // A shared fixture may declare tests for more than one spec.
      let owner = test.parent
      while (owner.type !== 'file') owner = owner.parent
      return [test.id, relative(config.rootDir, owner.location.file).split(sep).join('/')]
    })
  }

  onTestEnd(test, result) {
    this.finished.push(test.id)
    if (result.status === 'skipped') this.skipped.push(test.id)
  }

  onEnd() {
    const path = process.env.PW_INVENTORY
    if (!path) {
      console.log(JSON.stringify(this.cases))
      return
    }
    writeFileSync(path, JSON.stringify({
      selected: this.cases.map(([id]) => id).sort(),
      finished: this.finished,
      skipped: this.skipped
    }))
  }
}
