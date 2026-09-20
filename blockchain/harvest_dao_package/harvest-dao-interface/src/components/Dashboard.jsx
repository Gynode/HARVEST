import { motion } from 'framer-motion'
import { 
  TrendingUp, 
  Users, 
  Vote, 
  Wallet,
  ArrowUpRight,
  ArrowDownRight,
  Clock,
  CheckCircle,
  XCircle,
  AlertCircle
} from 'lucide-react'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { Badge } from '@/components/ui/badge'
import EmptyState from '@/components/EmptyState'
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, PieChart, Pie, Cell, BarChart, Bar } from 'recharts'

const Dashboard = () => {
  // No chain is deployed, nothing is funded, and no proposal has ever been
  // made, so there is no data to show — and these arrays are empty rather than
  // filled with sample figures. They previously held a funded treasury: a curve
  // rising to $52.7M, and an allocation of HRV, stablecoins and "yield bearing"
  // assets. A dashboard asserting $52.7M for an unfunded treasury is not a
  // mockup of the design, it is a claim about the world, and a false one.
  const treasuryData = []
  const assetAllocation = []
  const votingActivity = []

  // No proposals exist. The four that were listed here — including a "Treasury
  // Diversification Strategy" recorded as passed with 2,156 votes — described
  // governance that has never taken place.
  const recentProposals = []

  const getStatusIcon = (status) => {
    switch (status) {
      case 'active':
        return <Clock className="w-4 h-4 text-blue-500" />
      case 'passed':
        return <CheckCircle className="w-4 h-4 text-green-500" />
      case 'rejected':
        return <XCircle className="w-4 h-4 text-red-500" />
      case 'pending':
        return <AlertCircle className="w-4 h-4 text-yellow-500" />
      default:
        return null
    }
  }

  const getStatusColor = (status) => {
    switch (status) {
      case 'active':
        return 'bg-blue-100 text-blue-800 dark:bg-blue-900/20 dark:text-blue-300'
      case 'passed':
        return 'bg-green-100 text-green-800 dark:bg-green-900/20 dark:text-green-300'
      case 'rejected':
        return 'bg-red-100 text-red-800 dark:bg-red-900/20 dark:text-red-300'
      case 'pending':
        return 'bg-yellow-100 text-yellow-800 dark:bg-yellow-900/20 dark:text-yellow-300'
      default:
        return 'bg-gray-100 text-gray-800 dark:bg-gray-900/20 dark:text-gray-300'
    }
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-3xl font-bold text-gray-900 dark:text-white">Dashboard</h1>
          <p className="text-gray-600 dark:text-gray-400 mt-1">
            Overview of HARVEST DAO governance and treasury
          </p>
        </div>
        <div className="flex items-center space-x-2 text-sm text-gray-500 dark:text-gray-400">
          <div className="w-2 h-2 bg-gray-400 rounded-full"></div>
          <span>UI mockup — not connected to any chain</span>
        </div>
      </div>

      {/* Key Metrics */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.1 }}
        >
          <Card className="border-0 shadow-lg bg-gradient-to-br from-green-50 to-emerald-50 dark:from-green-900/20 dark:to-emerald-900/20">
            <CardContent className="p-6">
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-sm font-medium text-green-600 dark:text-green-400">Treasury Value</p>
                  <p className="text-2xl font-bold text-green-900 dark:text-green-100">$0</p>
                  <div className="flex items-center mt-1">
                    <span className="text-sm text-green-600 dark:text-green-400">Unfunded</span>
                  </div>
                </div>
                <div className="p-3 bg-green-500 rounded-lg">
                  <Wallet className="w-6 h-6 text-white" />
                </div>
              </div>
            </CardContent>
          </Card>
        </motion.div>

        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.2 }}
        >
          <Card className="border-0 shadow-lg bg-gradient-to-br from-blue-50 to-indigo-50 dark:from-blue-900/20 dark:to-indigo-900/20">
            <CardContent className="p-6">
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-sm font-medium text-blue-600 dark:text-blue-400">Active Members</p>
                  <p className="text-2xl font-bold text-blue-900 dark:text-blue-100">0</p>
                  <div className="flex items-center mt-1">
                    <span className="text-sm text-blue-600 dark:text-blue-400">No chain deployed</span>
                  </div>
                </div>
                <div className="p-3 bg-blue-500 rounded-lg">
                  <Users className="w-6 h-6 text-white" />
                </div>
              </div>
            </CardContent>
          </Card>
        </motion.div>

        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.3 }}
        >
          <Card className="border-0 shadow-lg bg-gradient-to-br from-purple-50 to-violet-50 dark:from-purple-900/20 dark:to-violet-900/20">
            <CardContent className="p-6">
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-sm font-medium text-purple-600 dark:text-purple-400">Active Proposals</p>
                  <p className="text-2xl font-bold text-purple-900 dark:text-purple-100">0</p>
                  <div className="flex items-center mt-1">
                    <span className="text-sm text-purple-600 dark:text-purple-400">None yet</span>
                  </div>
                </div>
                <div className="p-3 bg-purple-500 rounded-lg">
                  <Vote className="w-6 h-6 text-white" />
                </div>
              </div>
            </CardContent>
          </Card>
        </motion.div>

        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.4 }}
        >
          <Card className="border-0 shadow-lg bg-gradient-to-br from-orange-50 to-amber-50 dark:from-orange-900/20 dark:to-amber-900/20">
            <CardContent className="p-6">
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-sm font-medium text-orange-600 dark:text-orange-400">Voting Power</p>
                  <p className="text-2xl font-bold text-orange-900 dark:text-orange-100">&mdash;</p>
                  <div className="flex items-center mt-1">
                    <span className="text-sm text-orange-600 dark:text-orange-400">DAO not deployed</span>
                  </div>
                </div>
                <div className="p-3 bg-orange-500 rounded-lg">
                  <TrendingUp className="w-6 h-6 text-white" />
                </div>
              </div>
            </CardContent>
          </Card>
        </motion.div>
      </div>

      {/* Charts Section */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Treasury Growth */}
        <motion.div
          initial={{ opacity: 0, x: -20 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ delay: 0.5 }}
        >
          <Card className="border-0 shadow-lg">
            <CardHeader>
              <CardTitle>Treasury Growth</CardTitle>
              <CardDescription>Monthly treasury value in millions USD</CardDescription>
            </CardHeader>
            <CardContent>
              {treasuryData.length === 0 ? (
                <EmptyState>
                  No treasury yet. Nothing has been funded, so there is nothing to chart.
                </EmptyState>
              ) : (
              <ResponsiveContainer width="100%" height={300}>
                <LineChart data={treasuryData}>
                  <CartesianGrid strokeDasharray="3 3" className="opacity-30" />
                  <XAxis dataKey="month" />
                  <YAxis />
                  <Tooltip 
                    formatter={(value) => [`$${value}M`, 'Treasury Value']}
                    labelStyle={{ color: '#374151' }}
                    contentStyle={{ 
                      backgroundColor: 'white', 
                      border: '1px solid #e5e7eb',
                      borderRadius: '8px'
                    }}
                  />
                  <Line 
                    type="monotone" 
                    dataKey="value" 
                    stroke="#10b981" 
                    strokeWidth={3}
                    dot={{ fill: '#10b981', strokeWidth: 2, r: 6 }}
                    activeDot={{ r: 8, stroke: '#10b981', strokeWidth: 2 }}
                  />
                </LineChart>
              </ResponsiveContainer>
              )}
            </CardContent>
          </Card>
        </motion.div>

        {/* Asset Allocation */}
        <motion.div
          initial={{ opacity: 0, x: 20 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ delay: 0.6 }}
        >
          <Card className="border-0 shadow-lg">
            <CardHeader>
              <CardTitle>Asset Allocation</CardTitle>
              <CardDescription>Current treasury asset distribution</CardDescription>
            </CardHeader>
            <CardContent>
              {assetAllocation.length === 0 ? (
                <EmptyState>
                  The treasury holds no assets, so there is nothing to allocate.
                </EmptyState>
              ) : (
              <>
              <ResponsiveContainer width="100%" height={300}>
                <PieChart>
                  <Pie
                    data={assetAllocation}
                    cx="50%"
                    cy="50%"
                    innerRadius={60}
                    outerRadius={120}
                    paddingAngle={5}
                    dataKey="value"
                  >
                    {assetAllocation.map((entry, index) => (
                      <Cell key={`cell-${index}`} fill={entry.color} />
                    ))}
                  </Pie>
                  <Tooltip 
                    formatter={(value, name) => [`$${(value / 1000000).toFixed(1)}M`, name]}
                    contentStyle={{ 
                      backgroundColor: 'white', 
                      border: '1px solid #e5e7eb',
                      borderRadius: '8px'
                    }}
                  />
                </PieChart>
              </ResponsiveContainer>
              <div className="grid grid-cols-2 gap-2 mt-4">
                {assetAllocation.map((item, index) => (
                  <div key={index} className="flex items-center space-x-2">
                    <div 
                      className="w-3 h-3 rounded-full" 
                      style={{ backgroundColor: item.color }}
                    ></div>
                    <span className="text-sm text-gray-600 dark:text-gray-400">
                      {item.name} ({item.percentage}%)
                    </span>
                  </div>
                ))}
              </div>
              </>
              )}
            </CardContent>
          </Card>
        </motion.div>
      </div>

      {/* Recent Proposals */}
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ delay: 0.7 }}
      >
        <Card className="border-0 shadow-lg">
          <CardHeader>
            <CardTitle>Recent Proposals</CardTitle>
            <CardDescription>Latest governance proposals and their status</CardDescription>
          </CardHeader>
          <CardContent>
            {recentProposals.length === 0 ? (
              <EmptyState>
                No proposals yet. The governance validators are not written, so no proposal can be made.
              </EmptyState>
            ) : (
            <div className="space-y-4">
              {recentProposals.map((proposal) => (
                <div 
                  key={proposal.id}
                  className="flex items-center justify-between p-4 bg-gray-50 dark:bg-gray-800/50 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
                >
                  <div className="flex items-center space-x-4">
                    {getStatusIcon(proposal.status)}
                    <div>
                      <h4 className="font-medium text-gray-900 dark:text-white">
                        {proposal.title}
                      </h4>
                      <p className="text-sm text-gray-500 dark:text-gray-400">
                        {proposal.votes} votes • {proposal.timeLeft}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center space-x-3">
                    {proposal.status === 'active' && (
                      <div className="text-right">
                        <div className="text-sm font-medium text-gray-900 dark:text-white">
                          {proposal.support}% support
                        </div>
                        <Progress value={proposal.support} className="w-20 h-2" />
                      </div>
                    )}
                    <Badge className={getStatusColor(proposal.status)}>
                      {proposal.status}
                    </Badge>
                  </div>
                </div>
              ))}
            </div>
            )}
          </CardContent>
        </Card>
      </motion.div>
    </div>
  )
}

export default Dashboard

