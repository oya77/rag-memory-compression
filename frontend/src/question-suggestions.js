const library_questions = [
  ['多人学习', '东馆多人学习舱怎么预约？'],
  ['远程访问', '在家怎么查阅图书馆的电子资源？'],
  ['期刊和基藏报刊', '在淮海路馆怎么查阅往期期刊？'],
  ['读者证申领', '第一次办读者证，需要带什么？'],
  ['普通书刊借还', '借来的书快到期了，怎么续借？'],
  ['个人座位预约', '东馆三楼的座位怎么预约和签到？'],
  ['文印服务', '在东馆哪里可以打印或扫描？'],
  ['交通与开放时间', '东馆和淮海路馆分别怎么去？'],
  ['古籍家谱', '我想查纸本家谱，需要提前预约吗？'],
  ['参考外借', '参考借阅区的书可以带出馆吗？'],
]

export function suggest_questions(sources) {
  const lists = sources.map(({ library, docs }) => {
    const titles = docs.filter(doc => doc.current_version?.status === 'ready')
      .map(doc => doc.filename.replace(/\.[^.]+$/, '').trim())
      .filter(Boolean)
    const questions = library.name.includes('上海图书馆')
      ? library_questions.filter(([topic]) => titles.some(title => title.includes(topic))).map(([, question]) => question)
      : []
    return [...questions, ...titles.slice(0, 3).map(title => {
      const label = title.length > 36 ? title.slice(0, 35) + '…' : title
      return `《${label}》主要讲了什么？`
    })]
  })

  const questions = new Set()
  for (let index = 0; index < 3; index += 1) {
    for (const list of lists) {
      if (list[index]) questions.add(list[index])
      if (questions.size === 3) return [...questions]
    }
  }
  return [...questions]
}
