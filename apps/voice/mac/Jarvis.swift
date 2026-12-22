import Foundation
import FoundationModels
import SwiftUI

struct Reading: Codable, Sendable {
  let t: Double
  let v: Double?
  func fresh(_ now: Double) -> Double? {
    guard (0..<600).contains(now - t), let v, (1...125).contains(v) else { return nil }
    return v
  }
}
typealias Rooms = [String: Reading]

@Generable enum Query {
  case temperature, coldest, warmest, missing, other
}

func render(_ q: Query, _ rooms: Rooms, _ room: String?, now: Double = Date().timeIntervalSince1970)
  -> String
{
  if let room, q != .other, q != .temperature {
    return render(.temperature, rooms, room, now: now)
  }
  let valid = rooms.compactMapValues { $0.fresh(now) }
  let missing = rooms.keys.filter { valid[$0] == nil }.sorted()
  func degrees(_ v: Double) -> String { "\(v.formatted())°F" }
  switch q {
  case .temperature:
    guard let room, rooms[room] != nil else { return "Which room do you mean?" }
    guard let value = valid[room] else {
      return "I can’t verify the temperature in the \(room). There’s no current reading."
    }
    return "It’s \(degrees(value)) in the \(room)."
  case .missing:
    guard !rooms.isEmpty else { return "No room data is available." }
    return missing.isEmpty
      ? "All \(rooms.count) rooms have current readings."
      : "No current reading for \(missing.joined(separator: ", "))."
  case .coldest, .warmest:
    let cold = q == .coldest
    guard let value = cold ? valid.values.min() : valid.values.max() else {
      return "No current readings."
    }
    let names = valid.keys.filter { valid[$0] == value }.sorted().joined(separator: ", ")
    return
      "\(cold ? "Lowest" : "Highest") of \(valid.count) current readings is \(degrees(value)) in the \(names)."
  case .other:
    return
      "I can check room temperatures. I can’t change controls or answer personal questions here."
  }
}

@MainActor final class Agent: ObservableObject {
  @Published var rooms = Rooms()
  @Published var busy = false
  @Published var status = "Waiting for readings"
  @Published var answer = "Ask about a room, the coldest spot or missing readings."
  var last: Query?
  func reload() async {
    guard !busy else { return }
    busy = true
    defer { busy = false }
    status = "Reading Home Assistant…"
    answer = "Ask about a room, the coldest spot or missing readings."
    let path = Bundle.main.bundleURL.appendingPathComponent(
      "Contents/Resources/read.py"
    ).path
    rooms = await Task.detached {
      let p = Process()
      let pipe = Pipe()
      p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
      p.arguments = ["-I", path]
      p.standardOutput = pipe
      p.standardError = FileHandle.nullDevice
      do {
        try p.run()
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        guard p.terminationStatus == 0 else { return Rooms() }
        return try JSONDecoder().decode(Rooms.self, from: data)
      } catch { return Rooms() }
    }.value
    status =
      rooms.isEmpty
      ? "Couldn’t reach the room feed"
      : "Snapshot retrieved at " + Date().formatted(date: .omitted, time: .standard)
  }
  func ask(_ text: String) async {
    guard !busy, !text.isEmpty else { return }
    if rooms.isEmpty || rooms.values.allSatisfy({ Date().timeIntervalSince1970 - $0.t >= 600 }) {
      await reload()
    }
    guard !rooms.isEmpty else {
      answer = "No room data available."
      return
    }
    busy = true
    defer { busy = false }
    let words = text.lowercased().split(whereSeparator: { !$0.isLetter }).joined(separator: " ")
    let matches = rooms.keys.filter { (" " + words + " ").contains(" " + $0.lowercased() + " ") }
    guard matches.count < 2 else {
      answer = "Please ask about one room at a time."
      return
    }
    let room = matches.first
    let q: Query
    if room != nil
      && [
        "what s the temperature in ", "what is the temperature in ", "how warm is ", "how cold is ",
        "is it warm enough in ",
      ].contains(where: { words.hasPrefix($0) })
    {
      q = .temperature
    } else if let room, last != nil,
      [
        room.lowercased(), "and " + room.lowercased(), "what about the " + room.lowercased(),
        "what about " + room.lowercased(),
      ].contains(words)
    {
      q = .temperature
    } else {
      let session = LanguageModelSession(
        instructions:
          "Classify only. A request for a room reading or whether a room is warm enough is temperature. Lowest or highest room temperature is coldest or warmest. Sensors without readings is missing. Commands, changes and unrelated questions are other."
      )
      do {
        q = try await session.respond(
          to: String(text.prefix(300)), generating: Query.self,
          options: GenerationOptions(samplingMode: .greedy)
        ).content
      } catch {
        answer = "The on-device model is unavailable."
        return
      }
    }
    last = q == .other ? nil : q
    answer = render(q, rooms, room)
  }
}

struct Panel: View {
  @StateObject var agent = Agent()
  @State var input = ""
  func send() {
    let request = input
    input = ""
    Task { await agent.ask(request) }
  }
  var body: some View {
    VStack(alignment: .leading, spacing: 20) {
      HStack {
        Text("Jarvis").font(.largeTitle.bold())
        Spacer()
        Label("Read only", systemImage: "lock").foregroundStyle(.secondary)
      }
      Text(agent.answer).font(.title2).textSelection(.enabled).frame(minHeight: 68)
      HStack {
        TextField("What’s the temperature in the kitchen?", text: $input).onSubmit(send)
        Button("Ask", action: send).disabled(input.isEmpty)
      }.controlSize(.large).disabled(agent.busy)
      HStack {
        ForEach(["Which room is coldest?", "Any missing readings?"], id: \.self) { s in
          Button(s) {
            input = s
            send()
          }
        }
      }.disabled(agent.busy)
      Divider()
      HStack {
        if agent.busy { ProgressView().controlSize(.small) }
        Text(agent.status).foregroundStyle(.secondary)
        Spacer()
        Button("Refresh") { Task { await agent.reload() } }.disabled(agent.busy)
      }
    }.padding(28).frame(width: 570).task {
      if !CommandLine.arguments.contains("--ask") { await agent.reload() }
    }
  }
}
@main struct Jarvis: App {
  init() {
    if CommandLine.arguments.contains("--test") {
      let data: Rooms = ["Studio": Reading(t: 100, v: 71), "Den": Reading(t: 100, v: nil)]
      precondition(render(.temperature, data, "Studio", now: 101).contains("71"))
      precondition(render(.temperature, data, "Studio", now: 700).contains("verify"))
      precondition(render(.temperature, data, "Den", now: 101).contains("verify"))
      precondition(render(.coldest, data, nil, now: 101).contains("Studio"))
      precondition(render(.warmest, data, nil, now: 99).contains("No current"))
      precondition(render(.temperature, data, nil, now: 102).contains("Which"))
      precondition(render(.warmest, data, "Den", now: 101).contains("verify"))
      precondition(render(.other, data, "Studio", now: 101).contains("can’t change"))
      print("8 checks passed")
      exit(0)
    }
    if let i = CommandLine.arguments.firstIndex(of: "--ask") {
      let agent = Agent()
      Task {
        await agent.reload()
        print(agent.status)
        for text in CommandLine.arguments.dropFirst(i + 1) {
          let start = Date()
          await agent.ask(text)
          print(agent.answer, Date().timeIntervalSince(start))
        }
        exit(0)
      }
    }
  }
  var body: some Scene {
    Window("Jarvis", id: "jarvis") { Panel() }.windowResizability(.contentSize)
  }
}
