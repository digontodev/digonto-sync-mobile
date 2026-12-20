package dev.digonto.sync

import android.app.Application

class DigontoApp : Application() {
    override fun onCreate() {
        super.onCreate()
        SyncEngine.load(this)
    }
}
