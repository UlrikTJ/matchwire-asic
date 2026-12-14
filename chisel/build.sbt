name := "matchwire"
version := "0.1.0"

scalaVersion := "2.13.18"

scalacOptions ++= Seq(
  "-language:reflectiveCalls",
  "-deprecation",
  "-feature",
  "-Xcheckinit"
)

val chiselVersion = "7.17.0"
addCompilerPlugin("org.chipsalliance" % "chisel-plugin" % chiselVersion cross CrossVersion.full)

libraryDependencies ++= Seq(
  "org.chipsalliance" %% "chisel" % chiselVersion,
  "org.scalatest"     %% "scalatest" % "3.2.20" % Test
)

// Required for Chisel 7 firtool / ChiselSim simulation threads
Test / fork := true
